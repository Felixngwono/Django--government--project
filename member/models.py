# models.py — GovTracker Complete

import uuid
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import AbstractUser
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.utils import timezone

# ─────────────────────────────────────────────
# USER & AUTHENTICATION
# ─────────────────────────────────────────────

class User(AbstractUser):
    ROLE_CHOICES = [
        ('citizen',    'Citizen'),
        ('official',   'Government Official'),
        ('contractor', 'Contractor'),
        ('engineer',   'Engineer'),
        ('architect',  'Architect'),
        ('surveyor',   'Surveyor'),
        ('planner',    'Urban Planner'),
        ('developer',  'Software Developer'),
        ('analyst',    'Data Analyst'),
        ('manager',    'Project Manager'),
        ('staff',      'Staff'),
        ('admin',      'Administrator'),
        ('auditor',    'Auditor'),
        ('guest',      'Guest'),
    ]

    VERIFICATION_STATUS = [
        ('unverified', 'Unverified'),
        ('pending',    'Pending Verification'),
        ('verified',   'Verified'),
        ('suspended',  'Suspended'),
    ]

    email               = models.EmailField(unique=True)
    username            = models.CharField(max_length=20, unique=True)
    name                = models.CharField(max_length=50, null=True)
    role                = models.CharField(max_length=20, choices=ROLE_CHOICES, default='citizen')
    bio                 = models.TextField(null=True, blank=True)
    avatar              = models.ImageField(null=True, blank=True, upload_to='avatars/', default='avatar.png')
    profile             = models.ImageField(null=True, blank=True, upload_to='profiles/', default='avatar.png')
    phone_number        = models.CharField(max_length=20, null=True, blank=True)
    location            = models.CharField(max_length=255, null=True, blank=True)
    organization        = models.CharField(max_length=255, null=True, blank=True)
    verification_status = models.CharField(max_length=20, choices=VERIFICATION_STATUS, default='unverified')
    is_enduser          = models.BooleanField(default=False)
    is_verified         = models.BooleanField(default=False)
    two_factor_enabled  = models.BooleanField(default=False)
    notifications_enabled = models.BooleanField(default=True)
    last_login_ip       = models.GenericIPAddressField(null=True, blank=True)
    updated             = models.DateTimeField(auto_now=True)
    created_at          = models.DateTimeField(auto_now_add=True, null=True)

    USERNAME_FIELD  = 'email'
    REQUIRED_FIELDS = ['username']

    def __str__(self):
        return self.username

    @property
    def full_name(self):
        return self.name or f"{self.first_name} {self.last_name}".strip() or self.username

    @property
    def is_government(self):
        return self.role in ('official', 'staff', 'admin', 'auditor', 'manager')


class UserPermissionGroup(models.Model):
    """Fine-grained permission sets per role."""
    name        = models.CharField(max_length=100)
    roles       = models.JSONField(default=list)          # list of role strings
    permissions = models.JSONField(default=dict)          # { "can_approve_tenders": True, ... }
    created_at  = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name


class UserActivity(models.Model):
    """Track every meaningful user action for audit + AI analysis."""
    ACTION_TYPES = [
        ('login',        'Login'),
        ('logout',       'Logout'),
        ('view',         'Viewed Page'),
        ('create',       'Created Record'),
        ('update',       'Updated Record'),
        ('delete',       'Deleted Record'),
        ('download',     'Downloaded File'),
        ('submit',       'Submitted Form'),
        ('ai_query',     'AI Query'),
    ]
    user        = models.ForeignKey(User, on_delete=models.CASCADE, related_name='activity_logs')
    action      = models.CharField(max_length=20, choices=ACTION_TYPES)
    description = models.CharField(max_length=500)
    ip_address  = models.GenericIPAddressField(null=True, blank=True)
    metadata    = models.JSONField(default=dict, blank=True)  # extra context
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} — {self.action} @ {self.created_at}"


# ─────────────────────────────────────────────
# LOCATION & GEOGRAPHY
# ─────────────────────────────────────────────

class Region(models.Model):
    name = models.CharField(max_length=100)
    code = models.CharField(max_length=20, unique=True)

    def __str__(self):
        return self.name


class District(models.Model):
    name   = models.CharField(max_length=100)
    region = models.ForeignKey(Region, on_delete=models.CASCADE, related_name='districts')

    def __str__(self):
        return f"{self.name} — {self.region.name}"


class GovernmentAgency(models.Model):
    name = models.CharField(max_length=200, unique=True)
    code = models.CharField(max_length=50, unique=True, null=True, blank=True)
    description = models.TextField(blank=True)
    contact_email = models.EmailField(blank=True)
    contact_phone = models.CharField(max_length=30, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ['name']

    def __str__(self):
        return self.name


# ─────────────────────────────────────────────
# PROJECTS
# ─────────────────────────────────────────────

class ProjectCategory(models.Model):
    name        = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    icon        = models.CharField(max_length=50, blank=True)  # CSS icon class
    color       = models.CharField(max_length=10, blank=True)  # hex color

    def __str__(self):
        return self.name


class Project(models.Model):
    STATUS_CHOICES = [
        ('draft',     'Draft'),
        ('ongoing',   'Ongoing'),
        ('upcoming',  'Upcoming'),
        ('completed', 'Completed'),
        ('delayed',   'Delayed'),
        ('suspended', 'Suspended'),
        ('cancelled', 'Cancelled'),
        ('stalled',   'Stalled'),
    ]

    PRIORITY_CHOICES = [
        ('low',      'Low'),
        ('medium',   'Medium'),
        ('high',     'High'),
        ('critical', 'Critical'),
    ]

    # Identifiers
    reference_code      = models.CharField(max_length=50, unique=True, null=True, blank=True)

    # Core Info
    project_title       = models.CharField(max_length=200, null=True)
    project_description = models.TextField(null=True)
    project_location    = models.CharField(max_length=200, null=True)
    district            = models.ForeignKey(District, on_delete=models.SET_NULL, null=True, blank=True, related_name='projects')
    category            = models.ForeignKey(ProjectCategory, on_delete=models.SET_NULL, null=True, blank=True, related_name='projects')
    agency              = models.ForeignKey(GovernmentAgency, on_delete=models.SET_NULL, null=True, blank=True, related_name='projects')
    latitude            = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                               validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude           = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                               validators=[MinValueValidator(-180), MaxValueValidator(180)])

    # Agencies
    implementing_agency = models.CharField(max_length=200, null=True)
    supervising_agency  = models.CharField(max_length=200, null=True, blank=True)
    project_division    = models.ForeignKey('Project_Division', on_delete=models.SET_NULL, null=True, blank=True, related_name='projects')

    # Financial
    project_Budgeting   = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    amount_spent        = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    funding_source      = models.CharField(max_length=255, null=True, blank=True)

    # Media
    images              = models.ImageField(null=True, blank=True, upload_to='projects/')
    cover_image         = models.ImageField(null=True, blank=True, upload_to='projects/covers/')

    # Timeline
    start_date          = models.DateField(null=True, blank=True)
    end_date            = models.DateField(null=True, blank=True)
    actual_end_date     = models.DateField(null=True, blank=True)

    # People
    beneficiaries       = models.TextField(null=True)
    stakeholders        = models.TextField(null=True)
    project_manager     = models.CharField(max_length=100, null=True, blank=True)
    project_contractor  = models.CharField(max_length=100, null=True, blank=True)
    contact_email       = models.EmailField(null=True, blank=True)

    # Status
    project_status      = models.CharField(max_length=20, choices=STATUS_CHOICES, null=True, default='draft')
    priority            = models.CharField(max_length=10, choices=PRIORITY_CHOICES, default='medium')
    is_public           = models.BooleanField(default=True)
    is_featured         = models.BooleanField(default=False)

    # AI-Generated Fields
    ai_summary          = models.TextField(null=True, blank=True)  # AI-generated summary
    ai_risk_score       = models.FloatField(null=True, blank=True)  # AI-computed risk
    ai_completion_estimate = models.DateField(null=True, blank=True)  # AI prediction

    # Progress & Remarks
    impact              = models.TextField(blank=True, null=True)
    progress            = models.TextField(blank=True, null=True)
    remarks             = models.TextField(null=True, blank=True)
    progress_update     = models.DateTimeField(auto_now=True, null=True, blank=True)

    # Meta
    created_by          = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='created_projects')
    created_at          = models.DateTimeField(auto_now_add=True, null=True)
    updated_at          = models.DateTimeField(auto_now=True, null=True)

    class Meta:
        ordering = ['-start_date']

    def __str__(self):
        return self.project_title or "Untitled Project"

    @property
    def budget_remaining(self):
        return (self.project_Budgeting or 0) - (self.amount_spent or 0)

    @property
    def budget_utilization(self):
        if not self.project_Budgeting:
            return 0
        return round(float((self.amount_spent or 0) / self.project_Budgeting * 100), 2)

    @property
    def is_overdue(self):
        if self.end_date and self.project_status not in ('completed', 'cancelled'):
            return timezone.now().date() > self.end_date
        return False

    def clean(self):
        errors = {}
        if (self.latitude is None) != (self.longitude is None):
            errors['latitude'] = 'Provide both map coordinates, or leave both blank.'
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors['end_date'] = 'End date cannot be before start date.'
        if self.project_Budgeting is not None and self.project_Budgeting < 0:
            errors['project_Budgeting'] = 'Budget cannot be negative.'
        if self.amount_spent is not None and self.amount_spent < 0:
            errors['amount_spent'] = 'Amount spent cannot be negative.'
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        is_new = self._state.adding
        if not self.reference_code:
            self.reference_code = f"PRJ-{uuid.uuid4().hex[:8].upper()}"
        super().save(*args, **kwargs)
        if is_new:
            ProjectBaseline.objects.get_or_create(
                project=self,
                defaults={
                    'approved_budget': self.project_Budgeting,
                    'approved_start_date': self.start_date,
                    'approved_end_date': self.end_date,
                    'approved_by': self.created_by,
                },
            )


class ProjectBaseline(models.Model):
    """Original approved project cost and schedule, preserved for variance reporting."""
    project = models.OneToOneField(Project, on_delete=models.CASCADE, related_name='baseline')
    approved_budget = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    approved_start_date = models.DateField(null=True, blank=True)
    approved_end_date = models.DateField(null=True, blank=True)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    recorded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Approved baseline — {self.project}"


class ProjectChangeRequest(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='change_requests')
    tender = models.ForeignKey('Tender', on_delete=models.SET_NULL, null=True, blank=True,
                               related_name='change_requests')
    proposed_budget = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    proposed_start_date = models.DateField(null=True, blank=True)
    proposed_end_date = models.DateField(null=True, blank=True)
    proposed_contract_value = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    reason = models.TextField()
    supporting_document = models.FileField(upload_to='project_change_requests/', null=True, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='project_change_requests')
    reviewed_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='reviewed_project_changes')
    reviewer_comments = models.TextField(blank=True)
    requested_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-requested_at']

    def clean(self):
        errors = {}
        if not any(value is not None for value in (
            self.proposed_budget, self.proposed_start_date,
            self.proposed_end_date, self.proposed_contract_value,
        )):
            errors['reason'] = 'Provide at least one proposed budget, schedule, or contract value change.'
        if self.proposed_budget is not None and self.proposed_budget < 0:
            errors['proposed_budget'] = 'Proposed budget cannot be negative.'
        if self.proposed_contract_value is not None and self.proposed_contract_value < 0:
            errors['proposed_contract_value'] = 'Proposed contract value cannot be negative.'
        if self.proposed_contract_value is not None and not self.tender_id:
            errors['tender'] = 'Select the project tender before proposing a contract value change.'
        if self.proposed_start_date and self.proposed_end_date and self.proposed_end_date < self.proposed_start_date:
            errors['proposed_end_date'] = 'Proposed end date cannot be before proposed start date.'
        if self.tender_id and self.tender.project_id != self.project_id:
            errors['tender'] = 'The selected tender must belong to this project.'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"Change request for {self.project}"


class ProjectInspection(models.Model):
    OUTCOME_CHOICES = [
        ('passed', 'Passed'),
        ('corrective_action', 'Corrective Action Required'),
        ('blocked', 'Work Blocked'),
    ]

    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='inspections')
    stage = models.ForeignKey('ProjectStage', on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='inspections')
    inspected_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='project_inspections')
    inspected_at = models.DateTimeField(default=timezone.now)
    outcome = models.CharField(max_length=24, choices=OUTCOME_CHOICES)
    findings = models.TextField()
    corrective_deadline = models.DateField(null=True, blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                   validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True,
                                    validators=[MinValueValidator(-180), MaxValueValidator(180)])
    evidence = models.FileField(upload_to='project_inspections/%Y/%m/', null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-inspected_at']

    def clean(self):
        errors = {}
        if self.stage_id and self.stage.project_id != self.project_id:
            errors['stage'] = 'Inspection stage must belong to the selected project.'
        if (self.latitude is None) != (self.longitude is None):
            errors['latitude'] = 'Provide both inspection coordinates, or leave both blank.'
        if errors:
            raise ValidationError(errors)

    def __str__(self):
        return f"Inspection of {self.project} on {self.inspected_at:%Y-%m-%d}"


class ProjectTag(models.Model):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='tags')
    tag     = models.CharField(max_length=50)

    def __str__(self):
        return f"{self.tag} — {self.project.project_title}"


# ─────────────────────────────────────────────
# PROJECT STAGES & PROGRESS
# ─────────────────────────────────────────────

class ProjectStage(models.Model):
    STAGES = [
        ('planning',         'Planning & Design'),
        ('procurement',      'Procurement & Tendering'),
        ('site_clearance',   'Site Clearance & Land Preparation'),
        ('foundation',       'Foundation & Substructure'),
        ('superstructure',   'Superstructure / Main Works'),
        ('finishing',        'Finishing & Fittings'),
        ('inspection',       'Inspection & Quality Assurance'),
        ('construction',     'Construction (General)'),
        ('completion',       'Completion'),
        ('monitoring',       'Monitoring & Evaluation'),
        ('handover',         'Handover'),
        ('others',           'Others'),
    ]
    STATUS_CHOICES = [
        ('not_started', 'Not Started'),
        ('in_progress', 'In Progress'),
        ('completed',   'Completed'),
        ('delayed',     'Delayed'),
        ('on_hold',     'On Hold'),
    ]
    project             = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='stages')
    # Free text on purpose: the contractor types the exact stage they are
    # working on (e.g. "Roofing works, Block C"). STAGES is kept only as a
    # list of suggestions — it does NOT restrict what can be entered.
    stage_name          = models.CharField(max_length=100)
    description         = models.TextField(null=True, blank=True)
    start_date          = models.DateField(null=True, blank=True)
    end_date            = models.DateField(null=True, blank=True)
    progress_percentage = models.DecimalField(max_digits=5, decimal_places=2, default=0.00)
    status              = models.CharField(max_length=20, choices=STATUS_CHOICES, default='not_started', db_index=True)
    completed_on        = models.DateField(null=True, blank=True, help_text="Auto-set when the stage is marked completed.")
    is_current          = models.BooleanField(default=False)
    order               = models.PositiveIntegerField(default=0)
    class Meta:
        ordering = ['order']
    def __str__(self):
        return f"{self.project.project_title} — {self.stage_name}"
    def clean(self):
        errors = {}
        if self.start_date and self.end_date and self.end_date < self.start_date:
            errors['end_date'] = 'Stage end date cannot be before its start date.'
        if not 0 <= self.progress_percentage <= 100:
            errors['progress_percentage'] = 'Progress must be between 0 and 100.'
        if errors:
            raise ValidationError(errors)
    @property
    def is_completed(self):
        return self.status == 'completed' or self.progress_percentage >= 100
    @property
    def is_stage_overdue(self):
        from datetime import date
        if self.end_date and not self.is_completed:
            return self.end_date < date.today()
        return False
    def sync_status(self):
        """Derive stage status from progress/dates. Returns True if anything changed."""
        changed = False
        progress = int(self.progress_percentage or 0)
        if progress >= 100:
            if self.status != 'completed':
                self.status = 'completed'
                changed = True
            if not self.completed_on:
                self.completed_on = timezone.localdate()
                changed = True
        elif self.status == 'completed':
            # Progress fell back below 100 — un-complete.
            self.status = 'in_progress'
            self.completed_on = None
            changed = True
        elif progress > 0 and self.status == 'not_started':
            self.status = 'in_progress'
            changed = True
        return changed
    def sync_progress_from_milestones(self):
        """Recompute this stage's progress + status from its milestones.

        The stage tracks the average of its milestones, so completing each
        deliverable (land preparation, foundation, etc.) moves the stage
        forward automatically. Returns True if any field changed.
        """
        from django.db.models import Avg
        avg = self.milestones.aggregate(v=Avg('progress_percentage'))['v']
        changed = False
        if avg is not None:
            new_progress = round(avg)
            if self.progress_percentage != new_progress:
                self.progress_percentage = new_progress
                changed = True
        if self.sync_status():
            changed = True
        return changed


class ProgressUpdate(models.Model):
    project             = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='progress_updates')
    stage               = models.ForeignKey(ProjectStage, on_delete=models.SET_NULL, null=True, blank=True, related_name='progress_updates')
    reported_by         = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    description         = models.TextField()
    progress_percentage = models.IntegerField(default=0)
    challenges          = models.TextField(null=True, blank=True)
    next_steps          = models.TextField(null=True, blank=True)
    date_reported       = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-date_reported']

    def __str__(self):
        return f"Progress for {self.project.project_title} — {self.progress_percentage}%"

    def clean(self):
        errors = {}
        if not 0 <= self.progress_percentage <= 100:
            errors['progress_percentage'] = 'Progress must be between 0 and 100.'
        if self.stage_id and self.stage.project_id != self.project_id:
            errors['stage'] = 'Stage must belong to this project.'
        if errors:
            raise ValidationError(errors)


class Milestone(models.Model):
    VERIFICATION_STATUS_CHOICES = [
        ('not_submitted', 'Not Submitted'),
        ('pending', 'Pending Verification'),
        ('approved', 'Verified'),
        ('rejected', 'Verification Rejected'),
    ]

    STATUS_CHOICES = [
        ('pending',     'Pending'),
        ('in_progress', 'In Progress'),
        ('completed',   'Completed'),
        ('missed',      'Missed'),
    ]

    project             = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='milestones')
    stage               = models.ForeignKey(ProjectStage, on_delete=models.SET_NULL, null=True, blank=True, related_name='milestones')
    stage_description   = models.CharField(max_length=255, blank=True)
    title               = models.CharField(max_length=255)
    description         = models.TextField()
    due_date            = models.DateField(null=True, blank=True)
    completion_date     = models.DateField(null=True, blank=True)
    progress_percentage = models.IntegerField(default=0)
    status              = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    verification_status = models.CharField(max_length=20, choices=VERIFICATION_STATUS_CHOICES, default='not_submitted')
    verification_comments = models.TextField(blank=True)
    verified_by         = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='verified_milestones')
    verified_at         = models.DateTimeField(null=True, blank=True)

    def __str__(self):
        return f"{self.project.project_title} — {self.title}"

    @property
    def is_overdue(self):
        from datetime import date
        if self.due_date and self.status != 'completed':
            return self.due_date < date.today()
        return False

    @property
    def days_left(self):
        from datetime import date
        if self.due_date:
            return (self.due_date - date.today()).days
        return None

    def clean(self):
        errors = {}
        if not 0 <= self.progress_percentage <= 100:
            errors['progress_percentage'] = 'Progress must be between 0 and 100.'
        if self.stage_id and self.stage.project_id != self.project_id:
            errors['stage'] = 'Stage must belong to this project.'
        if errors:
            raise ValidationError(errors)

    def sync_completion(self):
        """Keep progress, status and completion date consistent."""
        if self.status == 'completed':
            self.progress_percentage = 100
            if not self.completion_date:
                self.completion_date = timezone.localdate()
        elif self.progress_percentage >= 100:
            self.status = 'completed'
            if not self.completion_date:
                self.completion_date = timezone.localdate()
        elif self.completion_date:
            self.completion_date = None

    def save(self, *args, **kwargs):
        self.sync_completion()
        super().save(*args, **kwargs)
    # ─────────────────────────────────────────────
    # BUDGET & FINANCE
# ─────────────────────────────────────────────

class Budget(models.Model):
    project          = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='budget')
    allocated_amount = models.DecimalField(max_digits=15, decimal_places=2)
    spent_amount     = models.DecimalField(max_digits=15, decimal_places=2, default=0.00)
    fiscal_year      = models.CharField(max_length=10, null=True, blank=True)
    last_updated     = models.DateTimeField(auto_now=True)
    notes            = models.TextField(null=True, blank=True)

    def __str__(self):
        return f"Budget for {self.project.project_title}"

    @property
    def utilization_rate(self):
        if not self.allocated_amount:
            return 0
        return round(float(self.spent_amount / self.allocated_amount * 100), 2)

    def clean(self):
        errors = {}
        if self.allocated_amount < 0:
            errors['allocated_amount'] = 'Cannot be negative.'
        if self.spent_amount < 0:
            errors['spent_amount'] = 'Cannot be negative.'
        if errors:
            raise ValidationError(errors)


class BudgetRevision(models.Model):
    """Track every budget change with justification."""
    budget       = models.ForeignKey(Budget, on_delete=models.CASCADE, related_name='revisions')
    old_amount   = models.DecimalField(max_digits=15, decimal_places=2)
    new_amount   = models.DecimalField(max_digits=15, decimal_places=2)
    reason       = models.TextField()
    approved_by  = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    revised_at   = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Revision for {self.budget.project.project_title}"


class ProjectExpense(models.Model):
    CATEGORY_CHOICES = [
        ('labour',     'Labour'),
        ('materials',  'Materials'),
        ('equipment',  'Equipment'),
        ('consultancy','Consultancy'),
        ('admin',      'Administration'),
        ('other',      'Other'),
    ]

    project     = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='expenses', null=True)
    stage       = models.ForeignKey('ProjectStage', on_delete=models.SET_NULL, null=True, blank=True, related_name='expenses', help_text="Optional: which stage this expense belongs to.")
    budget      = models.ForeignKey('Budget', on_delete=models.SET_NULL, null=True, blank=True, related_name='expense_items', help_text="Optional: budget line this expense is charged against.")
    title       = models.CharField(max_length=255, null=True)
    category    = models.CharField(max_length=20, choices=CATEGORY_CHOICES, null=True)
    amount      = models.DecimalField(max_digits=15, decimal_places=2, null=True)
    description = models.TextField(blank=True, null=True)
    receipt     = models.FileField(upload_to='receipts/', null=True, blank=True)
    recorded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    date        = models.DateField(default=timezone.localdate, null=True, help_text="Date the expense was incurred (can be backdated).")

    def __str__(self):
        return self.title or "Expense"


class ProgramFunding(models.Model):
    project        = models.ForeignKey(Project, related_name='funding', on_delete=models.CASCADE)
    amount         = models.DecimalField(max_digits=15, decimal_places=2)
    funding_source = models.CharField(max_length=255)
    funding_type   = models.CharField(max_length=50, choices=[
        ('grant', 'Grant'), ('loan', 'Loan'), ('internal', 'Internal'), ('donor', 'Donor')
    ], default='grant')
    date_funded    = models.DateTimeField(auto_now_add=True)
    reference      = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return f"{self.funding_source} — {self.amount} for {self.project.project_title}"


# ─────────────────────────────────────────────
# TENDER MANAGEMENT
# ─────────────────────────────────────────────

class Tender(models.Model):
    PROCUREMENT_METHODS = [
        ('open',       'Open Tender'),
        ('restricted', 'Restricted Tender'),
        ('rfq',        'Request for Quotation'),
        ('direct',     'Direct Procurement'),
        ('sole',       'Sole Sourcing'),
    ]

    STATUS_CHOICES = [
        ('draft',      'Draft'),
        ('published',  'Published'),
        ('closed',     'Closed'),
        ('evaluating', 'Evaluating'),
        ('awarded',    'Awarded'),
        ('cancelled',  'Cancelled'),
    ]

    project              = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='tenders', null=True, blank=True)
    reference_number     = models.CharField(max_length=100, unique=True, null=True, blank=True)
    title                = models.CharField(max_length=255, null=True, blank=True)
    description          = models.TextField(null=True, blank=True)
    procurement_method   = models.CharField(max_length=20, choices=PROCUREMENT_METHODS, default='open')
    estimated_budget     = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    opening_date         = models.DateField(null=True, blank=True)
    closing_date         = models.DateField(null=True, blank=True)
    eligibility_criteria = models.TextField(null=True, blank=True)
    evaluation_criteria  = models.TextField(null=True, blank=True)
    status               = models.CharField(max_length=20, choices=STATUS_CHOICES, default='draft')
    document             = models.FileField(upload_to='tenders/', null=True, blank=True)
    created_by           = models.ForeignKey(User, null=True, related_name='created_tenders', blank=True, on_delete=models.SET_NULL)
    is_published         = models.BooleanField(default=False)
    awarded_to           = models.ForeignKey('Contractor', null=True, blank=True, on_delete=models.SET_NULL, related_name='awarded_tenders')
    award_date           = models.DateField(null=True, blank=True)
    award_amount         = models.DecimalField(max_digits=15, decimal_places=2, null=True, blank=True)
    created_at           = models.DateTimeField(auto_now_add=True, null=True)

    def save(self, *args, **kwargs):
        if not self.reference_number:
            self.reference_number = f"TND-{uuid.uuid4().hex[:8].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.reference_number} — {self.project.project_title if self.project_id else 'Unassigned'}"

    def clean(self):
        errors = {}
        if self.opening_date and self.closing_date and self.closing_date < self.opening_date:
            errors['closing_date'] = 'Closing date cannot be before opening date.'
        if self.estimated_budget is not None and self.estimated_budget < 0:
            errors['estimated_budget'] = 'Budget cannot be negative.'
        if errors:
            raise ValidationError(errors)


class TenderApplication(models.Model):
    STATUS_CHOICES = [
        ('submitted',    'Submitted'),
        ('under_review', 'Under Review'),
        ('shortlisted',  'Shortlisted'),
        ('rejected',     'Rejected'),
        ('awarded',      'Awarded'),
    ]

    tender             = models.ForeignKey(Tender, on_delete=models.CASCADE, related_name='applications', null=True)
    applicant          = models.ForeignKey(User, on_delete=models.CASCADE, null=True)
    company_name       = models.CharField(max_length=200, null=True)
    company_email      = models.EmailField(null=True)
    company_phone      = models.CharField(max_length=20, null=True)
    proposal_document  = models.FileField(upload_to='tender_applications/', null=True, blank=True)
    cover_letter       = models.FileField(upload_to='tender_coverLetter/', blank=True, null=True)
    bid_amount         = models.DecimalField(max_digits=15, decimal_places=2, null=True)
    technical_score    = models.FloatField(default=0)
    financial_score    = models.FloatField(default=0)
    total_score        = models.FloatField(default=0)
    status             = models.CharField(max_length=20, choices=STATUS_CHOICES, default='submitted')
    evaluator_notes    = models.TextField(null=True, blank=True)
    submitted_at       = models.DateTimeField(auto_now_add=True)

    # AI Evaluation
    ai_technical_assessment = models.TextField(null=True, blank=True)
    ai_financial_assessment = models.TextField(null=True, blank=True)
    ai_recommendation       = models.CharField(max_length=50, null=True, blank=True)

    def __str__(self):
        return f"{self.company_name} — {self.tender.reference_number if self.tender_id else 'N/A'}"

    def clean(self):
        if self.bid_amount is not None and self.bid_amount < 0:
            raise ValidationError({'bid_amount': 'Bid amount cannot be negative.'})


class TenderEvaluationCriteria(models.Model):
    tender      = models.ForeignKey(Tender, on_delete=models.CASCADE, related_name='evaluation_criteria_items')
    criterion   = models.CharField(max_length=255)
    weight      = models.FloatField()  # percentage weight
    description = models.TextField(blank=True)

    def __str__(self):
        return f"{self.criterion} ({self.weight}%) — {self.tender.reference_number}"


# ─────────────────────────────────────────────
# CONTRACTORS
# ─────────────────────────────────────────────

class Contractor(models.Model):
    name             = models.CharField(max_length=255, null=True)
    company          = models.CharField(max_length=255, null=True)
    phone            = models.CharField(max_length=20, null=True)
    email            = models.EmailField(blank=True, null=True)
    location         = models.CharField(max_length=255, null=True)
    profile          = models.ImageField(upload_to='contractors/', null=True, blank=True)
    registration_no  = models.CharField(max_length=100, null=True, blank=True)
    category         = models.CharField(max_length=100, null=True, blank=True)  # e.g., Class A, B, C
    is_blacklisted   = models.BooleanField(default=False)
    blacklist_reason = models.TextField(null=True, blank=True)
    projects         = models.ManyToManyField(Project, related_name='contractors', blank=True)
    created_at       = models.DateTimeField(auto_now_add=True, null=True, blank=True)

    def __str__(self):
        return self.company or self.name or "Unnamed Contractor"

    @property
    def average_rating(self):
        ratings = self.contractorrating_set.all()
        if not ratings.exists():
            return 0
        scores = [(r.quality_score + r.speed_score + r.compliance_score) / 3 for r in ratings]
        return round(sum(scores) / len(scores), 2)


class ContractorDocument(models.Model):
    DOC_TYPES = [
        ('registration', 'Registration Certificate'),
        ('tax',          'Tax Clearance'),
        ('insurance',    'Insurance'),
        ('license',      'License'),
        ('other',        'Other'),
    ]
    contractor  = models.ForeignKey(Contractor, on_delete=models.CASCADE, related_name='documents')
    doc_type    = models.CharField(max_length=20, choices=DOC_TYPES)
    file        = models.FileField(upload_to='contractor_docs/')
    expiry_date = models.DateField(null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.get_doc_type_display()} — {self.contractor}"


class ContractorRating(models.Model):
    contractor        = models.ForeignKey(Contractor, on_delete=models.CASCADE, null=True)
    project           = models.ForeignKey(Project, on_delete=models.CASCADE)
    rated_by          = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    quality_score     = models.IntegerField(default=0)
    speed_score       = models.IntegerField(default=0)
    compliance_score  = models.IntegerField(default=0)
    comment           = models.TextField(blank=True, null=True)
    created_at        = models.DateTimeField(auto_now_add=True, null=True)

    def average_score(self):
        return round((self.quality_score + self.speed_score + self.compliance_score) / 3, 2)

    def clean(self):
        errors = {}
        for field in ('quality_score', 'speed_score', 'compliance_score'):
            score = getattr(self, field)
            if not 0 <= score <= 100:
                errors[field] = 'Scores must be between 0 and 100.'
        if errors:
            raise ValidationError(errors)


class StageReport(models.Model):
    REVIEW_STATUS_CHOICES = [
        ('pending', 'Pending Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    project             = models.ForeignKey(Project, on_delete=models.CASCADE)
    stage               = models.ForeignKey(ProjectStage, on_delete=models.CASCADE, null=True, blank=True)
    stage_description   = models.CharField(max_length=255, null=True, blank=True)  # free-text stage entered by contractor
    contractor          = models.ForeignKey(Contractor, on_delete=models.SET_NULL, null=True, blank=True)
    reported_by         = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    description         = models.TextField()
    progress_percentage = models.IntegerField(default=0)
    location            = models.CharField(max_length=255)
    photo               = models.ImageField(upload_to='stage_reports/', blank=True, null=True)
    weather_conditions  = models.CharField(max_length=100, null=True, blank=True)
    workforce_count     = models.IntegerField(null=True, blank=True)
    delay_reason        = models.TextField(blank=True)
    corrective_actions  = models.TextField(blank=True)
    supporting_document = models.FileField(upload_to='stage_reports/documents/', blank=True, null=True)
    review_status       = models.CharField(max_length=20, choices=REVIEW_STATUS_CHOICES, default='pending', db_index=True)
    reviewer_comments   = models.TextField(blank=True)
    reviewed_by         = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_stage_reports')
    reviewed_at         = models.DateTimeField(null=True, blank=True)
    created_at          = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        stage_label = self.stage.get_stage_name_display() if self.stage_id else (self.stage_description or 'Stage')
        return f"{self.project.project_title} — {stage_label}"

    def clean(self):
        errors = {}
        if not 0 <= self.progress_percentage <= 100:
            errors['progress_percentage'] = 'Progress must be between 0 and 100.'
        if self.stage_id and self.stage.project_id != self.project_id:
            errors['stage'] = 'Stage must belong to this project.'
        if not self.stage_id and not self.stage_description:
            errors['stage_description'] = 'Describe the stage you are working on or have completed.'
        if errors:
            raise ValidationError(errors)


class StageReportImage(models.Model):
    """Additional progress photos attached to a stage report (multi-image evidence)."""
    report = models.ForeignKey(StageReport, on_delete=models.CASCADE, related_name='images')
    image  = models.ImageField(upload_to='stage_reports/gallery/')
    caption = models.CharField(max_length=255, null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Image for report #{self.report_id}"


class StageReportAttachment(models.Model):
    report      = models.ForeignKey(StageReport, on_delete=models.CASCADE, related_name='attachments')
    file        = models.FileField(upload_to='stage_reports/attachments/')
    caption     = models.CharField(max_length=255, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    @property
    def media_kind(self):
        extension = self.file.name.rsplit('.', 1)[-1].lower() if '.' in self.file.name else ''
        if extension in {'mp4', 'mov', 'avi', 'mkv', 'webm'}:
            return 'video'
        if extension in {'jpg', 'jpeg', 'png', 'gif', 'webp'}:
            return 'image'
        return 'document'

    def __str__(self):
        return f"Attachment for report #{self.report_id}"


class ContractorPaymentRequest(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
        ('paid', 'Paid'),
    ]
    DISBURSEMENT_STATUS_CHOICES = [
        ('not_started', 'Not started'),
        ('pending', 'Awaiting M-Pesa confirmation'),
        ('successful', 'Successful'),
        ('failed', 'Failed'),
    ]

    project             = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='contractor_payment_requests')
    contractor          = models.ForeignKey(Contractor, on_delete=models.SET_NULL, null=True, blank=True, related_name='payment_requests')
    submitted_by        = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='contractor_payment_requests')
    invoice_number      = models.CharField(max_length=100, blank=True)
    title               = models.CharField(max_length=255)
    amount              = models.DecimalField(max_digits=15, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])
    description         = models.TextField(blank=True)
    invoice_file        = models.FileField(upload_to='contractor_invoices/')
    supporting_document = models.FileField(upload_to='contractor_invoices/supporting/', blank=True, null=True)
    status              = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    reviewer_comments   = models.TextField(blank=True)
    reviewed_by         = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_contractor_payments')
    reviewed_at         = models.DateTimeField(null=True, blank=True)
    paid_at             = models.DateTimeField(null=True, blank=True)
    paid_by             = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='processed_contractor_payments')
    disbursement_reference = models.CharField(max_length=100, blank=True)
    disbursement_status = models.CharField(max_length=20, choices=DISBURSEMENT_STATUS_CHOICES, default='not_started', db_index=True)
    mpesa_phone_number  = models.CharField(max_length=20, blank=True)
    mpesa_conversation_id = models.CharField(max_length=100, blank=True)
    mpesa_originator_conversation_id = models.CharField(max_length=100, blank=True)
    mpesa_result_code   = models.IntegerField(null=True, blank=True)
    mpesa_result_description = models.TextField(blank=True)
    # Africa's Talking SMS notification trail for contractor disbursements.
    sms_sent            = models.BooleanField(default=False)
    sms_sent_at         = models.DateTimeField(null=True, blank=True)
    sms_reference       = models.CharField(max_length=100, blank=True)
    sms_result          = models.TextField(blank=True)
    created_at          = models.DateTimeField(auto_now_add=True)
    updated_at          = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.invoice_number or self.title} — {self.project.project_title}"


class MpesaCallback(models.Model):
    CALLBACK_TYPE_CHOICES = [
        ('result', 'Payment result'),
        ('timeout', 'Queue timeout'),
    ]

    callback_type = models.CharField(max_length=10, choices=CALLBACK_TYPE_CHOICES)
    conversation_id = models.CharField(max_length=100)
    originator_conversation_id = models.CharField(max_length=100)
    result_code = models.IntegerField(null=True, blank=True)
    result_description = models.TextField(blank=True)
    transaction_receipt = models.CharField(max_length=100, blank=True)
    received_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=('callback_type', 'conversation_id', 'originator_conversation_id'),
                name='unique_mpesa_callback_event',
            ),
        ]


class MpesaPayment(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Awaiting M-Pesa confirmation'),
        ('successful', 'Successful'),
        ('failed', 'Failed'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='mpesa_payments')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    phone_number = models.CharField(max_length=20)
    description = models.CharField(max_length=100)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    checkout_request_id = models.CharField(max_length=100, unique=True, null=True, blank=True)
    merchant_request_id = models.CharField(max_length=100, blank=True)
    receipt_number = models.CharField(max_length=100, blank=True)
    result_code = models.IntegerField(null=True, blank=True)
    result_description = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f'M-Pesa payment {self.pk} ({self.status})'


# ─────────────────────────────────────────────
# CITIZEN ENGAGEMENT
# ─────────────────────────────────────────────

class CitizenSubmission(models.Model):
    CATEGORY_CHOICES = [
        ('suggestion', 'Suggestion'),
        ('complaint',  'Complaint'),
        ('report',     'Report Issue'),
        ('commendation','Commendation'),
    ]

    STATUS_CHOICES = [
        ('pending',   'Pending'),
        ('reviewed',  'Reviewed'),
        ('approved',  'Approved'),
        ('rejected',  'Rejected'),
        ('resolved',  'Resolved'),
    ]

    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE)
    title      = models.CharField(max_length=255)
    message    = models.TextField()
    category   = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    status     = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    project    = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name='citizen_submissions')
    attachment = models.FileField(upload_to='submissions/', null=True, blank=True)
    response   = models.TextField(null=True, blank=True)   # official response
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.title


class GovernmentRequest(models.Model):
    CATEGORY_CHOICES = [
        ('infrastructure', 'Infrastructure'),
        ('water',          'Water & Sanitation'),
        ('health',         'Health Services'),
        ('education',      'Education'),
        ('security',       'Security'),
        ('corruption',     'Corruption Report'),
        ('other',          'Other'),
    ]

    STATUS_CHOICES = [
        ('pending',     'Pending Review'),
        ('in_progress', 'Under Investigation'),
        ('responded',   'Official Response Provided'),
        ('resolved',    'Resolved'),
        ('rejected',    'Rejected / Dismissed'),
        ('closed',      'Closed'),
    ]

    PRIORITY_CHOICES = [
        ('low',      'Low Priority'),
        ('medium',   'Medium Priority'),
        ('high',     'High Priority'),
        ('urgent',   'Urgent Action Needed'),
    ]

    reference_no           = models.CharField(max_length=50, unique=True, null=True, blank=True)
    citizen                = models.ForeignKey(User, on_delete=models.CASCADE, related_name='citizen_requests')
    title                  = models.CharField(max_length=255)
    description            = models.TextField()
    category               = models.CharField(max_length=50, choices=CATEGORY_CHOICES)
    location               = models.CharField(max_length=255)
    priority               = models.CharField(max_length=20, choices=PRIORITY_CHOICES, default='medium')
    image                  = models.ImageField(upload_to='requests/', blank=True, null=True)
    status                 = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    assigned_to            = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='assigned_requests')
    official_response      = models.TextField(null=True, blank=True)
    responded_by           = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='responded_requests')
    responded_at           = models.DateTimeField(null=True, blank=True)
    ai_category_suggestion = models.CharField(max_length=50, null=True, blank=True)
    created_at             = models.DateTimeField(auto_now_add=True)
    updated_at             = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.reference_no or 'REQ'} — {self.title}"

    def save(self, *args, **kwargs):
        if not self.reference_no:
            self.reference_no = f"REQ-{uuid.uuid4().hex[:8].upper()}"
        super().save(*args, **kwargs)


class RequestStatusHistory(models.Model):
    """Every government-request status transition, in order.

    Mirrors ``ProjectStatusHistory`` so a citizen (or an auditor) can follow
    exactly how their request moved from the initial point to the final one:
    pending → in_progress → responded → resolved/closed/rejected, with who
    changed it and when. That is the accountability backbone for the
    citizen-request channel.
    """
    request      = models.ForeignKey(GovernmentRequest, on_delete=models.CASCADE,
                                     related_name='status_history')
    from_status  = models.CharField(max_length=20, null=True, blank=True)
    to_status    = models.CharField(max_length=20)
    source       = models.CharField(max_length=20, default='manual')  # manual | auto
    note         = models.CharField(max_length=255, null=True, blank=True)
    changed_by   = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                     blank=True, related_name='request_status_changes_made')
    changed_at   = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['changed_at']

    def __str__(self):
        return f"{self.request.reference_no}: {self.from_status or '—'} → {self.to_status} ({self.source})"


class ReportIssue(models.Model):
    STATUS_CHOICES = [
        ('pending',       'Pending'),
        ('investigating', 'Investigating'),
        ('resolved',      'Resolved'),
        ('dismissed',     'Dismissed'),
    ]

    SEVERITY_CHOICES = [
        ('low',      'Low'),
        ('moderate', 'Moderate'),
        ('high',     'High'),
        ('critical', 'Critical'),
    ]

    title             = models.CharField(max_length=255, null=True)
    project           = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='issues')
    user              = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    issue_description = models.TextField()
    severity          = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='moderate')
    status            = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    assigned_to       = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                          related_name='assigned_project_issues')
    response_due_at   = models.DateTimeField(null=True, blank=True)
    resolved          = models.BooleanField(default=False)
    resolution_notes  = models.TextField(null=True, blank=True)
    resolved_by       = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='resolved_issues')
    closed_at         = models.DateTimeField(null=True, blank=True)
    created_at        = models.DateTimeField(auto_now_add=True)
    updated_at        = models.DateTimeField(auto_now=True)

    @property
    def is_response_overdue(self):
        return (
            self.response_due_at is not None
            and timezone.now() > self.response_due_at
            and self.status not in {'resolved', 'dismissed'}
        )

    def __str__(self):
        return f"Issue on {self.project.project_title} by {self.user.username if self.user else 'Anonymous'}"


class IssueEvidence(models.Model):
    """Multiple evidence files (images, videos, documents) backing a reported issue."""
    FILE_KINDS = [
        ('image', 'Image'),
        ('video', 'Video'),
        ('document', 'Document'),
    ]

    issue      = models.ForeignKey(ReportIssue, on_delete=models.CASCADE, related_name='evidence_files')
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='uploaded_issue_evidences')
    file       = models.FileField(upload_to='issue_evidence/%Y/%m/')
    file_kind  = models.CharField(max_length=10, choices=FILE_KINDS, default='image')
    caption    = models.CharField(max_length=255, null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['uploaded_at']

    def __str__(self):
        return f"{self.file_kind}: {self.file.name} for issue #{self.issue_id}"

    def save(self, *args, **kwargs):
        if not self.file_kind or self.file_kind == 'image':
            name = (self.file.name or '').lower()
            if any(name.endswith(ext) for ext in ('.mp4', '.mov', '.avi', '.mkv', '.webm')):
                self.file_kind = 'video'
            elif any(name.endswith(ext) for ext in ('.pdf', '.doc', '.docx', '.xls', '.xlsx', '.txt', '.csv')):
                self.file_kind = 'document'
            else:
                self.file_kind = 'image'
        super().save(*args, **kwargs)


class IssueResponsePolicy(models.Model):
    severity = models.CharField(max_length=10, choices=ReportIssue.SEVERITY_CHOICES, unique=True)
    target_hours = models.PositiveIntegerField()
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['severity']

    def __str__(self):
        return f"{self.get_severity_display()} response target: {self.target_hours} hours"


class IssueResponse(models.Model):
    issue = models.ForeignKey(ReportIssue, on_delete=models.CASCADE, related_name='responses')
    author = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name='issue_responses')
    response = models.TextField()
    is_internal = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"Response to issue #{self.issue_id}"


class CitizenEvidence(models.Model):
    CATEGORY_CHOICES = [
        ('infrastructure', 'Infrastructure'),
        ('water', 'Water & Sanitation'),
        ('health', 'Health'),
        ('education', 'Education'),
        ('security', 'Security'),
        ('environment', 'Environment'),
        ('corruption', 'Corruption'),
        ('other', 'Other'),
    ]

    SEVERITY_CHOICES = [
        ('low', 'Low'),
        ('moderate', 'Moderate'),
        ('high', 'High'),
        ('critical', 'Critical'),
    ]

    EVIDENCE_TYPE_CHOICES = [
        ('photo', 'Photo'),
        ('video', 'Video'),
        ('document', 'Document'),
        ('audio', 'Audio'),
        ('other', 'Other'),
    ]

    user            = models.ForeignKey(User, on_delete=models.CASCADE)
    project         = models.ForeignKey(Project, on_delete=models.CASCADE)
    stage           = models.ForeignKey(ProjectStage, on_delete=models.CASCADE)
    category        = models.CharField(max_length=30, choices=CATEGORY_CHOICES, default='other')
    severity        = models.CharField(max_length=20, choices=SEVERITY_CHOICES, default='moderate')
    evidence_type   = models.CharField(max_length=20, choices=EVIDENCE_TYPE_CHOICES, default='photo')
    title           = models.CharField(max_length=255)
    description     = models.TextField()
    location        = models.CharField(max_length=255)
    coordinates     = models.CharField(max_length=255, blank=True, null=True)
    observed_at     = models.DateField(null=True, blank=True)
    notes           = models.TextField(blank=True, null=True)
    file            = models.FileField(
                        upload_to='citizen_evidence/%Y/%m/',
                        blank=True, null=True,
                        help_text="Photo, video, audio or document supporting this report.")
    # Verification workflow — status instead of a bare boolean, so reviewers
    # can record WHY evidence was accepted or rejected.
    STATUS_CHOICES = [
        ('pending',  'Pending Review'),
        ('under_discussion', 'Under Discussion'),
        ('verified', 'Verified'),
        ('rejected', 'Rejected'),
        ('agreed',   'Agreed / Resolved'),
    ]

    # Chat workflow:
    #  - endless two-way dialogue between the citizen and officials is allowed
    #    while the evidence is 'pending' or 'under_discussion' (or after a
    #    rejection the citizen disputes), so both sides can keep talking until
    #    they reach a shared understanding.
    #  - the conversation is only closed once BOTH parties confirm agreement
    #    (status becomes 'agreed').
    status          = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending', db_index=True)
    verified_by     = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='verified_evidence')
    verified_at     = models.DateTimeField(null=True, blank=True)
    review_notes    = models.TextField(blank=True, null=True, help_text="Reviewer comments (required when rejecting).")
    # Agreement tracking for the citizen ↔ official dialogue: each side marks
    # agreement independently; the evidence is only 'agreed' when both flags
    # are set. Until then the conversation stays open — endless communication.
    citizen_agreed  = models.BooleanField(default=False)
    official_agreed = models.BooleanField(default=False)
    agreed_at       = models.DateTimeField(null=True, blank=True)
    created_at      = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title

    def clean(self):
        if self.stage_id and self.stage.project_id != self.project_id:
            raise ValidationError({'stage': 'Stage must belong to this project.'})

    @property
    def is_verified(self):
        """Backwards-compatible: templates/views still use evidence.is_verified."""
        return self.status == 'verified'

    def verify(self, user, notes=''):
        self.status = 'verified'
        self.verified_by = user
        self.verified_at = timezone.now()
        if notes:
            self.review_notes = notes
        self.save(update_fields=['status', 'verified_by', 'verified_at', 'review_notes'])

    def reject(self, user, notes=''):
        self.status = 'rejected'
        self.verified_by = user
        self.verified_at = timezone.now()
        self.review_notes = notes or 'Rejected without comment.'
        self.save(update_fields=['status', 'verified_by', 'verified_at', 'review_notes'])

    # ── Endless-dialogue / agreement workflow ─────────────────────────────
    @property
    def discussion_open(self):
        """True while the two parties can keep exchanging messages.
        The conversation only closes once mutual agreement is reached."""
        return self.status in ('pending', 'under_discussion', 'rejected', 'verified') \
            and self.status != 'agreed' \
            and not (self.citizen_agreed and self.official_agreed)

    @property
    def is_agreed(self):
        return self.status == 'agreed' or (self.citizen_agreed and self.official_agreed)

    def mark_under_discussion(self):
        """Move evidence into the discussion phase (e.g. after a reply)."""
        if self.status == 'pending':
            self.status = 'under_discussion'
            self.save(update_fields=['status'])

    def set_party_agreement(self, party, agreed):
        """Record one side's agreement. Only when BOTH sides agree does the
        evidence move to the final 'agreed' state and the conversation close."""
        if party == 'citizen':
            self.citizen_agreed = agreed
        elif party == 'official':
            self.official_agreed = agreed
        else:
            raise ValueError("party must be 'citizen' or 'official'")

        if self.citizen_agreed and self.official_agreed:
            self.status = 'agreed'
            self.agreed_at = timezone.now()
        elif self.status == 'agreed':
            # One side withdrew agreement — reopen the dialogue.
            self.status = 'under_discussion'
            self.agreed_at = None
        self.save(update_fields=['citizen_agreed', 'official_agreed', 'status', 'agreed_at'])


class EvidenceResponse(models.Model):
    """A threaded conversation on a citizen evidence record.

    Officials / superusers can post responses so the citizen knows their
    submission was actually reviewed and acted upon, and the citizen can
    reply back with follow-up information."""
    AUTHOR_TYPES = [
        ('official', 'Official / Responsible Person'),
        ('citizen', 'Citizen'),
    ]

    evidence    = models.ForeignKey(CitizenEvidence, on_delete=models.CASCADE, related_name='responses')
    user        = models.ForeignKey(User, on_delete=models.CASCADE, related_name='evidence_responses')
    author_type = models.CharField(max_length=10, choices=AUTHOR_TYPES, default='citizen')
    message     = models.TextField()
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"{self.get_author_type_display()} reply on {self.evidence.title}"


class Participation(models.Model):
    user      = models.ForeignKey(User, on_delete=models.CASCADE)
    project   = models.ForeignKey(Project, on_delete=models.CASCADE)
    content   = models.TextField(null=True, blank=True)
    joined_at = models.DateTimeField(auto_now_add=True)
    is_active = models.BooleanField(default=True)

    def __str__(self):
        return f"{self.user.username} — {self.project.project_title}"


class MilestoneStageEvidence(models.Model):
    """Evidence (images, videos or documents) attached when a project stage
    or milestone is added. Multiple files of any kind are supported."""
    FILE_KINDS = [
        ('image', 'Image'),
        ('video', 'Video'),
        ('document', 'Document'),
    ]

    stage        = models.ForeignKey(ProjectStage, on_delete=models.CASCADE, null=True, blank=True, related_name='evidences')
    milestone    = models.ForeignKey(Milestone, on_delete=models.CASCADE, null=True, blank=True, related_name='evidences')
    project      = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='evidences')
    uploaded_by  = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='uploaded_evidences')
    file         = models.FileField(upload_to='milestone_stage_evidence/%Y/%m/')
    file_kind    = models.CharField(max_length=10, choices=FILE_KINDS, default='image')
    caption      = models.CharField(max_length=255, null=True, blank=True)
    uploaded_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['uploaded_at']

    def __str__(self):
        target = self.stage or self.milestone
        return f"{self.file_kind}: {self.file.name} for {target or self.project}"

    def save(self, *args, **kwargs):
        # Infer the file kind from the extension if not set explicitly.
        if not self.file_kind or self.file_kind == 'image':
            name = (self.file.name or '').lower()
            if any(name.endswith(ext) for ext in ('.mp4', '.mov', '.avi', '.mkv', '.webm')):
                self.file_kind = 'video'
            elif any(name.endswith(ext) for ext in ('.pdf', '.doc', '.docx', '.xls', '.xlsx', '.txt', '.csv')):
                self.file_kind = 'document'
            else:
                self.file_kind = 'image'
        super().save(*args, **kwargs)


class Comment(models.Model):
    project    = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='comments')
    user       = models.ForeignKey(User, on_delete=models.CASCADE)
    parent     = models.ForeignKey('self', on_delete=models.CASCADE, null=True, blank=True, related_name='replies')  # threaded comments
    content    = models.TextField()
    is_flagged = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Comment by {self.user.username} on {self.project.project_title}"


class DiscussionTopic(models.Model):
    TOPIC_TAGS = [
        ('general',    'General'),
        ('project',    'Project talk'),
        ('question',   'Question'),
        ('corruption', 'Corruption watch'),
        ('success',    'Success story'),
    ]
    title      = models.CharField(max_length=200)
    tag        = models.CharField(max_length=20, choices=TOPIC_TAGS, default='general')
    body       = models.TextField(null=True, blank=True)
    project    = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name='discussions')
    author     = models.ForeignKey(User, on_delete=models.CASCADE, related_name='discussion_topics')
    is_pinned  = models.BooleanField(default=False)
    is_closed  = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        ordering = ['-is_pinned', '-created_at']

    def __str__(self):
        return self.title

    @property
    def reply_count(self):
        return self.replies.count()


class DiscussionReply(models.Model):
    topic      = models.ForeignKey(DiscussionTopic, on_delete=models.CASCADE, related_name='replies', null=True)
    author     = models.ForeignKey(User, on_delete=models.CASCADE, related_name='discussion_replies', null=True)
    content    = models.TextField( null=True)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        ordering = ['created_at']

    def __str__(self):
        return f"Reply by {self.author.username} on {self.topic.title}"


class Feedback(models.Model):
    RATING_CHOICES = [(i, str(i)) for i in range(1, 6)]

    full_name    = models.CharField(max_length=50, null=True)
    email        = models.EmailField(null=True, blank=True)
    phone_number = models.CharField(max_length=15, null=True)
    feedback     = models.TextField(null=True)
    rating       = models.IntegerField(choices=RATING_CHOICES, null=True, blank=True)
    project      = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True, related_name='feedback')
    created_at   = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        return self.full_name or "Feedback"


class Testimonial(models.Model):
    name         = models.CharField(max_length=100, null=True)
    content      = models.TextField(null=True)
    user         = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True)
    phone_number = models.CharField(max_length=15, null=True, blank=True)
    project      = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='testimonials', null=True)
    image        = models.ImageField(upload_to='testimonials/', null=True, blank=True)
    rating       = models.PositiveSmallIntegerField(default=5, validators=[MinValueValidator(1), MaxValueValidator(5)])
    is_approved  = models.BooleanField(default=False)
    is_featured  = models.BooleanField(default=False)
    moderation_note = models.TextField(blank=True)
    created_at   = models.DateTimeField(auto_now_add=True)
    updated_at   = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Testimonial by {self.name or 'Anonymous'}"


class Contact(models.Model):
    name       = models.CharField(max_length=100)
    email      = models.EmailField()
    subject    = models.CharField(max_length=255, null=True, blank=True)
    message    = models.TextField()
    is_replied = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, null=True)

    def __str__(self):
        return self.name


# ─────────────────────────────────────────────
# MEDIA & DOCUMENTS
# ─────────────────────────────────────────────

class Media(models.Model):
    MEDIA_TYPES = [
        ('image', 'Image'),
        ('video', 'Video'),
        ('pdf',   'PDF Document'),
    ]
    project     = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='media', null=True)
    file        = models.FileField(upload_to='project_media/')
    media_type  = models.CharField(max_length=10, choices=MEDIA_TYPES, default='image')
    caption     = models.CharField(max_length=255, null=True, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Media for {self.project.project_title if self.project_id else 'N/A'}"


class ProjectDocument(models.Model):
    DOC_CATEGORIES = [
        ('contract',    'Contract'),
        ('report',      'Report'),
        ('plan',        'Plan'),
        ('certificate', 'Certificate'),
        ('other',       'Other'),
    ]
    project     = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='documents')
    name        = models.CharField(max_length=200)
    category    = models.CharField(max_length=20, choices=DOC_CATEGORIES, default='other')
    file        = models.FileField(upload_to='project_docs/')
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    uploaded_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} — {self.project.project_title}"


class PDF(models.Model):
    project            = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='pdfs', null=True, blank=True)
    title              = models.CharField(max_length=255, null=True)
    document           = models.FileField(upload_to='pdfs/document', blank=True, null=True)
    pdf_file           = models.FileField(upload_to='pdfs/', blank=True, null=True)
    uploaded_at        = models.DateTimeField(auto_now_add=True, null=True)
    project_title      = models.CharField(max_length=255, null=True)
    project_status     = models.CharField(max_length=100, null=True)
    implementing_agency = models.CharField(max_length=255, null=True)

    def __str__(self):
        return self.title or self.project_title or "Untitled Document"


class ProgressReport(models.Model):
    project      = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='progress_reports')
    report_title = models.CharField(max_length=255)
    description  = models.TextField()
    report_file  = models.FileField(upload_to='progress_reports/')
    created_by   = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at   = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Report: {self.report_title} — {self.project.project_title}"


# ─────────────────────────────────────────────
# NOTIFICATIONS & AUDIT
# ─────────────────────────────────────────────

class Notification(models.Model):
    NOTIFICATION_TYPES = [
        ('project',       'New Project'),
        ('participation', 'Project Participation'),
        ('comment',       'New Comment'),
        ('update',        'Project Update'),
        ('tender',        'Tender Alert'),
        ('issue',         'Issue Reported'),
        ('deadline',      'Project Deadline Alert'),
        ('ai',            'AI Recommendation'),
        ('system',        'System Alert'),
    ]

    user              = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications', null=True, db_column='recipient_id')
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPES, null=True)
    title             = models.CharField(max_length=255, null=True)
    message           = models.TextField(null=True)
    link              = models.CharField(max_length=255, null=True, blank=True)
    is_read           = models.BooleanField(default=False)
    created_at        = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.title} -> {self.user}"


class AuditLog(models.Model):
    user       = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    action     = models.CharField(max_length=255)
    model_name = models.CharField(max_length=100, null=True, blank=True)
    object_id  = models.IntegerField(null=True, blank=True)
    changes    = models.JSONField(default=dict, blank=True)
    timestamp  = models.DateTimeField(auto_now_add=True)
    project    = models.ForeignKey(Project, on_delete=models.SET_NULL, null=True, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    # ── Append-only governance ──────────────────────────────────────────
    # The audit trail is the accountability backbone of the platform: it must
    # never be quietly erased. Rows are therefore append-only by default. If a
    # record genuinely must be hidden from public view, an officer with the
    # override role marks it "suppressed" (with a written reason) instead of
    # deleting it. The raw row, including the suppression metadata, stays in
    # the database forever.
    SUPPRESSION_REASONS = [
        ('privacy',   'Contains personal / private data'),
        ('duplicate', 'Duplicate entry'),
        ('error',     'Recorded in error'),
        ('legal',     'Legal hold / court order'),
        ('other',     'Other — see suppression_reason'),
    ]
    is_suppressed      = models.BooleanField(default=False, db_index=True)
    suppressed_by      = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                            related_name='suppressed_audit_logs')
    suppressed_at      = models.DateTimeField(null=True, blank=True)
    suppression_reason = models.CharField(max_length=20, choices=SUPPRESSION_REASONS, null=True, blank=True)
    suppression_note   = models.TextField(null=True, blank=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f"{self.user} — {self.action} — {self.timestamp}"

    def delete(self, *args, **kwargs):
        # Hard deletion of an audit record is forbidden — it destroys the
        # accountability trail. Use ``suppress()`` to hide a row instead.
        raise ValidationError(
            'AuditLog records are append-only and cannot be deleted. '
            'Use the suppression workflow to hide a record.'
        )

    def suppress(self, by_user, reason=None, note=None):
        """Mark this audit record as suppressed (hidden) without deleting it."""
        self.is_suppressed = True
        self.suppressed_by = by_user
        self.suppressed_at = timezone.now()
        self.suppression_reason = reason or 'other'
        self.suppression_note = (note or '').strip() or None
        self.save(update_fields=[
            'is_suppressed', 'suppressed_by', 'suppressed_at',
            'suppression_reason', 'suppression_note',
        ])

    def restore(self, by_user):
        """Un-suppress a previously hidden audit record."""
        self.is_suppressed = False
        self.suppressed_by = by_user
        self.suppressed_at = timezone.now()
        self.suppression_reason = None
        self.suppression_note = None
        self.save(update_fields=[
            'is_suppressed', 'suppressed_by', 'suppressed_at',
            'suppression_reason', 'suppression_note',
        ])


class ProjectStatusHistory(models.Model):
    """Every project status transition, in order. The statuses page uses this
    to show how the project moved from its initial point to the final one."""
    project     = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='status_history')
    from_status = models.CharField(max_length=20, null=True, blank=True)
    to_status   = models.CharField(max_length=20)
    source      = models.CharField(max_length=20, default='auto')  # auto | manual | time_sweep
    note        = models.CharField(max_length=255, null=True, blank=True)
    changed_by  = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='status_changes_made')
    changed_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['changed_at']

    def __str__(self):
        return f"{self.project} : {self.from_status or '—'} → {self.to_status} ({self.source})"


class Announcement(models.Model):
    LEVEL_CHOICES = [
        ('info',     'Info'),
        ('warning',  'Warning'),
        ('critical', 'Critical'),
        ('success',  'Success'),
    ]
    title      = models.CharField(max_length=255)
    message    = models.TextField()
    level      = models.CharField(max_length=20, choices=LEVEL_CHOICES)
    is_active  = models.BooleanField(default=True)
    target_roles = models.JSONField(default=list, blank=True)  # [] = all users
    expires_at = models.DateTimeField(null=True, blank=True)
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.title


# ─────────────────────────────────────────────
# RISK MANAGEMENT
# ─────────────────────────────────────────────

class ProjectRisk(models.Model):
    RISK_LEVELS = [('low', 'Low'), ('medium', 'Medium'), ('high', 'High'), ('critical', 'Critical')]
    STATUS_CHOICES = [('open', 'Open'), ('mitigated', 'Mitigated'), ('closed', 'Closed')]

    project          = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='risks')
    risk_description = models.TextField(null=True)
    risk_level       = models.CharField(max_length=10, choices=RISK_LEVELS)
    likelihood       = models.CharField(max_length=10, choices=RISK_LEVELS, null=True, blank=True)
    impact_rating    = models.CharField(max_length=10, choices=RISK_LEVELS, null=True, blank=True)
    mitigation_plan  = models.TextField(null=True, blank=True)
    owner            = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    status           = models.CharField(max_length=10, choices=STATUS_CHOICES, default='open')
    created_at       = models.DateTimeField(auto_now_add=True)
    updated_at       = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Risk for {self.project.project_title} — {self.risk_level}"


# ─────────────────────────────────────────────
# STAKEHOLDERS & TEAMS
# ─────────────────────────────────────────────

class Stakeholder(models.Model):
    name            = models.CharField(max_length=255)
    contact_details = models.TextField()
    role_in_program = models.TextField()
    project         = models.ForeignKey(Project, related_name='stakeholder_list', on_delete=models.CASCADE, null=True, default=True)
    organization    = models.CharField(max_length=255, null=True, blank=True)

    def __str__(self):
        return self.name


class Team(models.Model):
    name        = models.CharField(max_length=100)
    role        = models.CharField(max_length=100)
    image       = models.ImageField(upload_to='team/', null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    facebook    = models.URLField(blank=True, null=True)
    instagram   = models.URLField(blank=True, null=True)
    twitter     = models.URLField(blank=True, null=True)
    linkedin    = models.URLField(blank=True, null=True)
    whatsapp    = models.CharField(max_length=20, blank=True, null=True)
    created_at  = models.DateTimeField(auto_now_add=True, null=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return self.name


# ─────────────────────────────────────────────
# AI INTEGRATION
# ─────────────────────────────────────────────

class AIChatSession(models.Model):
    user       = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='ai_chat_sessions')
    title      = models.CharField(max_length=255, default='New Conversation')
    context    = models.JSONField(default=dict, blank=True)  # pinned project, filters, etc.
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return f"{self.user.username}: {self.title}"


class AIChatMessage(models.Model):
    ROLE_CHOICES = [('user', 'User'), ('assistant', 'Assistant'), ('system', 'System')]

    session    = models.ForeignKey(AIChatSession, on_delete=models.CASCADE, related_name='messages')
    role       = models.CharField(max_length=12, choices=ROLE_CHOICES)
    content    = models.TextField()
    model      = models.CharField(max_length=255, blank=True)
    tokens     = models.IntegerField(null=True, blank=True)
    feedback   = models.CharField(max_length=255, choices=[('good', 'Good'), ('bad', 'Bad')], null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at']


class AIIssueAssessment(models.Model):
    REVIEW_CHOICES = [
        ('pending',  'Pending Staff Review'),
        ('approved', 'Approved'),
        ('rejected', 'Rejected'),
    ]

    issue              = models.ForeignKey(ReportIssue, on_delete=models.CASCADE, related_name='ai_assessments')
    category           = models.CharField(max_length=255)
    urgency            = models.CharField(max_length=255)
    confidence         = models.PositiveSmallIntegerField(default=0)
    summary            = models.TextField()
    recommended_action = models.TextField()
    model              = models.CharField(max_length=255, blank=True)
    provider           = models.CharField(max_length=255, default='heuristic')
    review_status      = models.CharField(max_length=255, choices=REVIEW_CHOICES, default='pending')
    reviewed_by        = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='reviewed_ai_assessments')
    reviewed_at        = models.DateTimeField(null=True, blank=True)
    created_at         = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"AI Assessment for Issue #{self.issue_id} ({self.urgency})"


class AIProjectAnalysis(models.Model):
    """AI-generated analytical insight for a project."""
    ANALYSIS_TYPES = [
        ('risk',         'Risk Analysis'),
        ('completion',   'Completion Prediction'),
        ('budget',       'Budget Analysis'),
        ('performance',  'Performance Review'),
        ('sentiment',    'Citizen Sentiment'),
    ]

    project       = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='ai_analyses')
    analysis_type = models.CharField(max_length=20, choices=ANALYSIS_TYPES)
    summary       = models.TextField()
    data          = models.JSONField(default=dict)  # structured output from AI
    confidence    = models.FloatField(default=0)
    model         = models.CharField(max_length=100, blank=True)
    created_at    = models.DateTimeField(auto_now_add=True)
    is_latest     = models.BooleanField(default=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.get_analysis_type_display()} for {self.project.project_title}"


class AISearchLog(models.Model):
    """Log AI-powered searches for improvement."""
    user       = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    query      = models.TextField()
    results    = models.JSONField(default=list)
    model      = models.CharField(max_length=100, blank=True)
    latency_ms = models.IntegerField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Search: {self.query[:50]}"


class AIReportGeneration(models.Model):
    """Track AI-generated report summaries."""
    STATUS_CHOICES = [
        ('pending',   'Pending'),
        ('generated', 'Generated'),
        ('failed',    'Failed'),
    ]

    project      = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='ai_reports', null=True)
    requested_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True)
    report_type  = models.CharField(max_length=255)
    prompt       = models.TextField(blank=True)
    output       = models.TextField(blank=True)
    status       = models.CharField(max_length=255, choices=STATUS_CHOICES, default='pending')
    model        = models.CharField(max_length=255, blank=True)
    created_at   = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"AI Report ({self.report_type}) — {self.project}"


# ─────────────────────────────────────────────
# ACTIVITY TRACKING & IMPACT
# ─────────────────────────────────────────────

class Activity(models.Model):
    project       = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='activities')
    title         = models.CharField(max_length=255)
    description   = models.TextField()
    activity_date = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Activity: {self.title} for {self.project.project_title}"


class ProgramImpact(models.Model):
    project          = models.ForeignKey(Project, related_name='impacts', on_delete=models.CASCADE)
    metric_name      = models.CharField(max_length=255)
    metric_value     = models.FloatField()
    unit             = models.CharField(max_length=50, null=True, blank=True)
    measurement_date = models.DateField()
    verified         = models.BooleanField(default=False)

    def __str__(self):
        return f"Impact: {self.metric_name} for {self.project.project_title}"


class ProjectUpdate(models.Model):
    project     = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='updates')
    title       = models.CharField(max_length=255)
    description = models.TextField()
    image       = models.ImageField(upload_to='project_updates/', null=True, blank=True)
    posted_by   = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    update_date = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"Update: {self.title} for {self.project.project_title}"


class ProjectReport(models.Model):
    project      = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='reports')
    report_title = models.CharField(max_length=255)
    report_file  = models.FileField(upload_to='project_reports/')
    report_date  = models.DateTimeField(auto_now_add=True)
    prepared_by  = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)

    def __str__(self):
        return f"Report: {self.report_title} for {self.project.project_title}"


# ─────────────────────────────────────────────
# MISC SUPPORTING MODELS
# ─────────────────────────────────────────────

class Project_type(models.Model):
    name          = models.CharField(max_length=100)
    description   = models.TextField(blank=True)
    is_active     = models.BooleanField(default=True)
    created_by    = models.ForeignKey(User, on_delete=models.SET_NULL, blank=True, null=True, related_name='project_types_created')
    project_Types = models.ManyToManyField(Project, related_name='project_types', blank=True)
    created_at    = models.DateTimeField(auto_now_add=True, null=True)
    updated_at    = models.DateTimeField(auto_now=True, null=True)

    def __str__(self):
        return self.name


class Project_Division(models.Model):
    name              = models.CharField(max_length=200, null=True, blank=True)
    code              = models.CharField(max_length=50, unique=True, null=True, blank=True)
    description       = models.TextField(null=True, blank=True)
    project_type      = models.ForeignKey(Project_type, on_delete=models.SET_NULL, null=True, blank=True, related_name='divisions')
    head_of_division  = models.CharField(max_length=150, null=True, blank=True)
    head_user         = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='headed_divisions')
    contact_email     = models.EmailField(null=True, blank=True)
    contact_phone     = models.CharField(max_length=30, null=True, blank=True)
    office_location   = models.CharField(max_length=255, null=True, blank=True)
    allocated_budget  = models.DecimalField(max_digits=15, decimal_places=2, default=0.00, null=True, blank=True)
    image             = models.ImageField(upload_to='divisions/', null=True, blank=True)
    is_active         = models.BooleanField(default=True)
    project_name      = models.ManyToManyField(Project, related_name='project_list', blank=True)
    created_at        = models.DateTimeField(auto_now_add=True, null=True)
    updated_at        = models.DateTimeField(auto_now=True, null=True)

    class Meta:
        verbose_name = "Project Division"
        verbose_name_plural = "Project Divisions"
        ordering = ['name', '-created_at']

    def __str__(self):
        if self.name:
            return self.name
        if self.project_type:
            return f"{self.project_type.name} Division"
        first = self.project_name.first()
        return first.project_title if first else f"Division #{self.id}"

    def save(self, *args, **kwargs):
        if not self.code and self.name:
            import uuid
            self.code = f"DIV-{uuid.uuid4().hex[:6].upper()}"
        super().save(*args, **kwargs)

    @property
    def head_display(self):
        if self.head_of_division and str(self.head_of_division).strip():
            return str(self.head_of_division).strip()
        if self.head_user:
            return self.head_user.full_name
        return "Not Assigned"

    @property
    def total_projects_count(self):
        return self.project_name.count()

    @property
    def total_budget_allocated(self):
        if self.allocated_budget and float(self.allocated_budget) > 0:
            return self.allocated_budget
        from django.db.models import Sum
        return self.project_name.aggregate(total=Sum('project_Budgeting'))['total'] or 0.00

    @property
    def total_budget_spent(self):
        from django.db.models import Sum
        return self.project_name.aggregate(total=Sum('amount_spent'))['total'] or 0.00

    @property
    def utilization_rate(self):
        allocated = float(self.total_budget_allocated or 0)
        spent = float(self.total_budget_spent or 0)
        if not allocated:
            return 0.0
        return round((spent / allocated) * 100, 1)


# ─────────────────────────────────────────────
# GOVTRACKER AI INTELLIGENCE ENGINE
# ─────────────────────────────────────────────

class AIFinding(models.Model):
    """An explainable, auditable AI finding with a human-in-the-loop review trail."""

    CATEGORY_CHOICES = [
        ('financial_progress', 'Financial/Physical Progress Mismatch'),
        ('progress_jump',      'Unusual Progress Change'),
        ('progress_inactivity','Project Inactivity'),
        ('cost_anomaly',       'Cost Anomaly vs Peers'),
        ('peer_outlier',       'Statistical Peer Outlier'),
        ('duplicate',          'Possible Duplicate Project'),
        ('relationship',       'Relationship Anomaly'),
        ('contractor',         'Contractor Behaviour'),
        ('procurement',        'Procurement Anomaly'),
        ('reporting',          'Reporting Inconsistency'),
        ('complaints',         'Citizen Complaint Signal'),
        ('delay_prediction',   'Delay Prediction'),
        ('cost_overrun',       'Cost Overrun Prediction'),
        ('data_quality',       'Data Quality'),
    ]

    STATUS_CHOICES = [
        ('pending',     'Pending Human Review'),
        ('investigating', 'Under Investigation'),
        ('confirmed',   'Confirmed Anomaly'),
        ('false_positive', 'False Positive'),
    ]

    SEVERITY_CHOICES = [
        ('low',      'Low'),
        ('medium',   'Medium'),
        ('high',     'High'),
        ('critical', 'Critical'),
    ]

    finding_code   = models.CharField(max_length=20, unique=True, null=True, blank=True)
    project        = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='ai_findings', null=True, blank=True)
    contractor     = models.ForeignKey(Contractor, on_delete=models.SET_NULL, null=True, blank=True, related_name='ai_findings')
    tender         = models.ForeignKey(Tender, on_delete=models.SET_NULL, null=True, blank=True, related_name='ai_findings')
    category       = models.CharField(max_length=30, choices=CATEGORY_CHOICES)
    title          = models.CharField(max_length=255)
    finding        = models.TextField()
    reason         = models.TextField(blank=True)
    confidence     = models.FloatField(default=0)          # 0-100
    severity       = models.CharField(max_length=10, choices=SEVERITY_CHOICES, default='medium')
    priority_score = models.FloatField(default=0)          # 0-100 ranking score
    evidence       = models.JSONField(default=list, blank=True)   # list of evidence strings
    data           = models.JSONField(default=dict, blank=True)   # structured metrics
    status         = models.CharField(max_length=255, choices=STATUS_CHOICES, default='pending')
    reviewed_by    = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name='reviewed_ai_findings')
    reviewed_at    = models.DateTimeField(null=True, blank=True)
    review_notes   = models.TextField(null=True, blank=True)
    model          = models.CharField(max_length=100, blank=True)
    created_at     = models.DateTimeField(auto_now_add=True)
    is_active      = models.BooleanField(default=True)      # latest run's findings

    class Meta:
        ordering = ['-priority_score', '-created_at']

    def save(self, *args, **kwargs):
        if not self.finding_code:
            self.finding_code = f"AN-{uuid.uuid4().hex[:6].upper()}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.finding_code} — {self.title}"

    @property
    def severity_color(self):
        return {'critical': 'rose', 'high': 'orange', 'medium': 'amber', 'low': 'emerald'}.get(self.severity, 'slate')


class AIEngineRun(models.Model):
    """Audit record for each full engine sweep."""
    projects_scanned = models.IntegerField(default=0)
    findings_created = models.IntegerField(default=0)
    findings_active  = models.IntegerField(default=0)
    model            = models.CharField(max_length=100, default='govtracker-engine-v1')
    duration_ms      = models.IntegerField(null=True, blank=True)
    created_by       = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True)
    created_at       = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Engine run {self.created_at:%Y-%m-%d %H:%M} — {self.findings_created} findings"
