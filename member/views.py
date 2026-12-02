from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
import json
import logging
from smtplib import SMTPException
from urllib.parse import quote
from xml.sax.saxutils import escape as xml_escape
from django.conf import settings
from django.core.exceptions import ValidationError
from datetime import datetime
from django.utils import timezone
from django.db import models
import pdfkit
from django.contrib import messages
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.tokens import default_token_generator
from django.core.mail import EmailMultiAlternatives
from django.core.paginator import Paginator
from django.utils.crypto import constant_time_compare, get_random_string
from django.contrib.auth.password_validation import validate_password
from django.db import models, transaction
from django.db.models.deletion import ProtectedError
from django.db.models import Avg, Count, FloatField, Max, Q, Sum, Subquery, OuterRef, Value
from django.db.models.functions import Coalesce, TruncDate, TruncMonth
from django.http import HttpResponse, HttpResponseBadRequest, JsonResponse
from django.utils.timesince import timesince
from django.utils.encoding import force_bytes, force_str
from django.utils.http import url_has_allowed_host_and_scheme, urlsafe_base64_decode, urlsafe_base64_encode
from django.views.decorators.http import require_GET, require_POST
from django.views.decorators.csrf import csrf_exempt
from django.shortcuts import get_object_or_404, redirect, render
from django.http import HttpResponseForbidden
from django.template.loader import get_template
from django.template.loader import render_to_string
from django.urls import reverse
from django.utils import timezone as django_timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from reportlab.lib.styles import getSampleStyleSheet
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from ai.project_analysis import generate_project_analyses
from .forms import (AuditLogForm, BudgetForm, CitizenEvidenceForm, CommentForm, ContactUsForm, ContractorDocumentForm, ContractorPaymentRequestForm, ContractorProfileForm, ContractorRatingForm, ExpenseInlineForm, FeedbackForm, GovernmentAgencyForm, GovernmentRequestForm, IssueInlineForm, MediaForm, MilestoneForm, MilestoneInlineForm, MpesaCheckoutForm, MyUserCreationForm, NotificationForm, ProfessionalAccountRegistrationForm, ProgressReportForm, ProjectChangeRequestForm, ProjectCreationForm, ProjectDivisionForm, ProjectExpenseForm, ProjectInspectionForm, ProjectStageForm, ProjectStageInlineForm, ProjectTypeForm, ReportIssueForm, TeamsForm, TenderApplicationForm, TenderForm, TestimonialForm, UserManagementForm, participationForm,)
from .models import (PDF, Announcement, AuditLog, Budget, BudgetRevision, CitizenEvidence, CitizenSubmission, Comment, Contractor, ContractorDocument, ContractorPaymentRequest, ContractorRating, DiscussionReply, DiscussionTopic, Feedback, GovernmentAgency, GovernmentRequest, IssueEvidence, IssueResponse, IssueResponsePolicy, Media, Milestone, MpesaCallback, MpesaPayment, Notification, Participation, ProgramImpact, ProgressReport, ProgressUpdate, Project, ProjectBaseline, ProjectCategory, ProjectChangeRequest, ProjectDocument, Project_Division, Project_type, ProjectExpense, ProjectInspection, ProjectRisk, ProjectStage, ProjectStatusHistory, ReportIssue, MilestoneStageEvidence, StageReport, StageReportAttachment, StageReportImage, Stakeholder, Team, Tender, TenderApplication, Testimonial, User,)
from .workflow import DELETE_ROLES, OFFICER_ROLES, PROJECT_ROLES, PROJECT_WORKER_ROLES, TENDER_AWARD_ROLES, USER_MANAGEMENT_ROLES, _contractors_for_user, assigned_projects, apply_status_change, audit, blacklisted_contractor_for_application, contractor_assigned_to_project, contractor_is_blacklisted, has_role, is_forward_transition, notify, project_worker_assigned_to_project, record_request_status_change, refresh_project_status, role_required, user_assigned_to_project, user_has_permission
from .models import ProjectStatusHistory
from .mpesa import DarajaError, DarajaRejected, get_access_token, normalize_kenyan_phone, submit_b2c_payment, submit_stk_push
from .payments import PaymentSmsError, send_payment_sms
from .africastalking import AfricaTalkingError, send_sms as send_africastalking_sms

CONTRACTOR_DELETE_ROLES = {'admin', 'official'}
logger = logging.getLogger(__name__)


def _status_progress_context(project):
    """Shared context for the statuses page: the project's full status path
    (initial point → … → current) plus the current point in the lifecycle."""
    history = list(project.status_history.all())
    if not history and project.project_status:
        # Seed the initial point for projects that predate the history model.
        history = [ProjectStatusHistory(project=project, from_status=None,
                                        to_status=project.project_status, source='initial')]
    path = [h.to_status for h in history]
    from member.workflow import STATUS_RANK
    ordered = sorted(set(path), key=lambda s: STATUS_RANK.get(s, 0))
    return {
        'status_path': history,          # ordered transitions with timestamps
        'status_lifecycle': ordered,     # unique statuses in lifecycle order
        'status_current_index': ordered.index(project.project_status) if project.project_status in ordered else 0,
        'status_lifecycle_steps': ['draft', 'upcoming', 'ongoing', 'delayed', 'completed'],
    }


def _render_delete_confirmation(
    request,
    template_name,
    *,
    title,
    kind,
    name,
    return_url,
    details=None,
    warning="Any records associated with this item may also be removed.",
):
    return render(
        request,
        template_name,
        {
            'delete_title': title,
            'delete_kind': kind,
            'delete_name': name or f'Untitled {kind.lower()}',
            'delete_return_url': return_url,
            'delete_details': [
                {'label': label, 'value': value}
                for label, value in (details or [])
                if value
            ],
            'delete_warning': warning,
        },
    )





def get_participants_for_request(request, limit=None):
    if request.user.is_superuser:
        queryset = Participation.objects.all()
    elif request.user.is_authenticated:
        queryset = Participation.objects.filter(user=request.user)
    else:
        queryset = Participation.objects.none()

    queryset = queryset.select_related('user', 'project').order_by('-joined_at')
    if limit is not None:
        return queryset[:limit]
    return queryset



@role_required(*OFFICER_ROLES)
def generate_report(request):
    snapshot = _system_report_snapshot(include_details=False)
    return render(request, 'generate_pdf.html', {
        'generated_at': snapshot['generated_at'],
        'sections': snapshot['sections'],
        'projects': snapshot['projects'],
        'overdue_project_ids': snapshot['overdue_project_ids'],
        'summary': snapshot['summary'],
    })

@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def export_report_pdf(request):
    return export_pdf(request)



@login_required(login_url='login')
def AboutUs(request):
    participants = get_participants_for_request(request, limit=5)
    team_members = Team.objects.all()[:6]
    testimonials = Testimonial.objects.filter(is_approved=True).order_by('-is_featured', '-created_at')[:3]
    projects = Project.objects.all()

    context = {
        'participants': participants,
        'team_members': team_members,
        'testimonials': testimonials,
        'total_projects': projects.count(),
        'ongoing_count': projects.filter(project_status='ongoing').count(),
        'completed_count': projects.filter(project_status='completed').count(),
        'delayed_count': projects.filter(project_status='delayed').count(),
        'total_budget': projects.aggregate(total=Sum('project_Budgeting'))['total'] or 0,
        'total_spent': projects.aggregate(total=Sum('amount_spent'))['total'] or 0,
        'total_users': User.objects.count(),
        'total_agencies': Project_Division.objects.count(),
        'total_testimonials': Testimonial.objects.filter(is_approved=True).count(),
    }
    return render(request, 'about_us.html', context=context)


def Home(request):
    projects= Project.objects.filter(project_status='ongoing').count()
    print(projects)
    context ={'projects':projects}
    return render(request, 'home.html', context)

@login_required(login_url='login')
def Participation_details(request,pk):
    participation=get_object_or_404(Participation.objects.select_related('user', 'project'), id=pk)
    participants = get_participants_for_request(request, limit=6)

    form=participationForm(instance=participation)
    if request.method=='POST':
        form=participationForm(request.POST, instance=participation)
        if form.is_valid():
            form.save()
            messages.success(request, 'Participation details and feedback updated successfully!')
            return redirect('participation_details',pk=pk)

    context={'participation':participation, 'participants': participants,'form':form}
    return render(request,'participation_details.html',context)


@login_required(login_url='login')
def Notifications(request):

    new_projects = Project.objects.order_by('-start_date')[:4]
    new_participants = Participation.objects.order_by('-joined_at')[:4]

    notifications = []

    # build notifications list
    for project in new_projects:
        notifications.append({
            "message": f"New project: {project.project_title}",
            "link": f"/project/{project.id}/",
            "time": project.start_date
        })

    for p in new_participants:
        notifications.append({
            "message": f"{p.user.username} joined {p.project.project_title}",
            "link": f"/project/{p.project.id}/",
            "time": p.joined_at
        })

    # sort
    notifications = sorted(notifications, key=lambda x: x["time"], reverse=True)

    context = {
        "notifications": notifications,
        "notification_count": len(notifications)
    }

    return render(request, "notifications.html", context)

@login_required(login_url='login')
def dashboard(request):
    ongoingcount=Project.objects.filter(project_status__iexact='ongoing').count()
    upcomingcount=Project.objects.filter(project_status__iexact='upcoming').count()
    completedcount=Project.objects.filter(project_status__iexact='completed').count()
    delayedcount=Project.objects.filter(project_status__iexact='delayed').count()
    stalledcount=Project.objects.filter(project_status__iexact='stalled').count()
    allproject=Project.objects.all().count()
    users=User.objects.all().count()
    people=User.objects.all()
    agencies=Project_Division.objects.all().count()
    projects = Project.objects.values('project_status').annotate(total=Count('id')).order_by('-total')
    projects_by_location = (
        Project.objects.exclude(project_location__isnull=True)
        .exclude(project_location='')
        .values('project_location')
        .annotate(total=Count('id'))
        .order_by('-total')[:5]
    )
    pro = Project.objects.all().order_by('-start_date')[:5]

    # Aggregate project counts by status for the chart (case-insensitive mapping)
    status_labels = [choice[1] for choice in Project.STATUS_CHOICES]
    status_counts = [0] * len(status_labels)
    status_index_map = {choice[0].lower(): idx for idx, choice in enumerate(Project.STATUS_CHOICES)}

    unspecified_count = 0
    for item in projects:
        raw_key = (item['project_status'] or '').strip()
        key_lower = raw_key.lower()
        if key_lower in status_index_map:
            status_counts[status_index_map[key_lower]] += item['total']
        else:
            unspecified_count += item['total']

    if unspecified_count > 0:
        status_labels.append('Other / Unspecified')
        status_counts.append(unspecified_count)

    # Aggregate budget per month using actual project records
    months = []
    month_labels = []
    allocated = [0] * 12
    used = [0] * 12
    today = datetime.today()
    month_date = today.replace(day=1)
    for _ in range(12):
        months.append((month_date.year, month_date.month))
        month_labels.append(month_date.strftime('%b %Y'))
        month_date = (
            month_date.replace(year=month_date.year - 1, month=12)
            if month_date.month == 1
            else month_date.replace(month=month_date.month - 1)
        )
    months.reverse()
    month_labels.reverse()

    monthly_projects = (
        Project.objects
        .annotate(eff_date=Coalesce('start_date', TruncDate('created_at')))
        .filter(eff_date__isnull=False, eff_date__gte=(today - timedelta(days=365)).date())
        .annotate(month=TruncMonth('eff_date'))
        .values('month')
        .annotate(
            total_budget=Sum('project_Budgeting'),
            used_budget=Sum('amount_spent')
        )
        .order_by('month')
    )

    monthly_map = {(item['month'].year, item['month'].month): {'allocated': float(item['total_budget'] or 0), 'used': float(item['used_budget'] or 0)} for item in monthly_projects if item['month']}
    for idx, month_key in enumerate(months):
        month_data = monthly_map.get(month_key, {'allocated': 0.0, 'used': 0.0})
        allocated[idx] = month_data['allocated']
        used[idx] = month_data['used']

    # Count projects started during the last twelve months for the dashboard line chart.
    project_months = (
        Project.objects
        .annotate(eff_date=Coalesce('start_date', TruncDate('created_at')))
        .filter(eff_date__isnull=False, eff_date__gte=(today - timedelta(days=365)).date())
        .annotate(month=TruncMonth('eff_date'))
        .values('month')
        .annotate(count=Count('id'))
    )
    project_counts_by_month = {(item['month'].year, item['month'].month): item['count'] for item in project_months if item['month']}
    project_counts = [project_counts_by_month.get(month_key, 0) for month_key in months]

    participants = get_participants_for_request(request, limit=5)
    attention_projects = Project.objects.filter(
        Q(project_status__iexact='delayed') |
        Q(project_status__iexact='suspended') |
        Q(project_status__iexact='stalled') |
        Q(end_date__lt=today.date(), project_status__in=['ongoing', 'Ongoing', 'upcoming', 'Upcoming'])
    ).order_by('end_date')[:4]
    open_issues = ReportIssue.objects.exclude(status__in=['resolved', 'dismissed'])
    recent_issues = open_issues.select_related('project').order_by('-created_at')[:4]
    recent_projects = Project.objects.order_by('-created_at')[:4]

    total_budget_allocated = Project.objects.aggregate(total=Sum('project_Budgeting'))['total'] or 0
    total_budget_spent = Project.objects.aggregate(total=Sum('amount_spent'))['total'] or 0
    budget_utilization = round((float(total_budget_spent) / float(total_budget_allocated)) * 100, 1) if total_budget_allocated else 0

    context={'ongoingcount':ongoingcount,
             'upcomingcount':upcomingcount,
             'completedcount':completedcount,
             'delayedcount':delayedcount,
             'stalledcount':stalledcount,
             'allproject':allproject,
             'users':users,
             'project':projects,
             'agencies':agencies,
             'projects':projects,
             'location_labels': [item['project_location'] for item in projects_by_location],
             'location_counts': [item['total'] for item in projects_by_location],
             'people':people,
             'participants':participants,
             'projects_per_month': status_counts,
             'months': month_labels,
             'allocated': allocated,
             'used': used,
             'month_labels': month_labels,
             'project_counts': project_counts,
             'attention_projects': attention_projects,
             'open_issues_count': open_issues.count(),
             'recent_issues': recent_issues,
             'recent_projects': recent_projects,
             'project_status_labels': status_labels,
             'pro':pro,
             'total_budget_allocated': total_budget_allocated,
             'total_budget_spent': total_budget_spent,
             'budget_utilization': budget_utilization
             }
    return render(request, 'dashboard.html',context)

@login_required(login_url='login')
def ContactusPage(request):
    participants = get_participants_for_request(request, limit=4)

    form = ContactUsForm()

    if request.method == 'POST':
            form = ContactUsForm(request.POST)
            if form.is_valid():
                form.save()
                messages.success(request, 'Your message has been sent successfully. We will get back to you soon!')
                return redirect('contactus')

    context={
        'form': form,
        'participants': participants,
        'total_projects': Project.objects.count(),
        'total_users': User.objects.count(),
        'total_agencies': Project_Division.objects.count(),
        'total_testimonials': Testimonial.objects.filter(is_approved=True).count(),
    }
    return render(request, 'contact_us.html', context)

@login_required(login_url='login')
def Testimonials(request):
    query = request.GET.get('q', '').strip()
    selected_project = request.GET.get('project', '')
    selected_rating = request.GET.get('rating', '')
    testimonials = Testimonial.objects.select_related('project', 'user')
    if not request.user.is_superuser:
        testimonials = testimonials.filter(Q(is_approved=True) | Q(user=request.user))
    if query:
        testimonials = testimonials.filter(
            Q(name__icontains=query)
            | Q(content__icontains=query)
            | Q(project__project_title__icontains=query)
        )
    if selected_project.isdigit():
        testimonials = testimonials.filter(project_id=selected_project)
    if selected_rating in {'1', '2', '3', '4', '5'}:
        testimonials = testimonials.filter(rating=int(selected_rating))

    page_obj = Paginator(testimonials.order_by('-is_featured', '-created_at'), 9).get_page(
        request.GET.get('page')
    )
    published_stats = Testimonial.objects.filter(is_approved=True).aggregate(
        total=Count('id'),
        average_rating=Avg('rating'),
    )

    context = {
        'testimonials': page_obj,
        'page_obj': page_obj,
        'is_paginated': page_obj.has_other_pages(),
        'projects': Project.objects.order_by('project_title'),
        'selected_project': selected_project,
        'selected_rating': selected_rating,
        'query': query,
        'pending_count': Testimonial.objects.filter(is_approved=False).count() if request.user.is_superuser else 0,
        'published_count': published_stats['total'],
        'average_rating': published_stats['average_rating'],
    }
    return render(request, 'testimonials.html', context)

@login_required(login_url='login')
def testimonial_details(request,pk):
    testimonial=get_object_or_404(Testimonial,id=pk)
    if not testimonial.is_approved and not (request.user.is_superuser or testimonial.user_id == request.user.id):
        messages.error(request, 'This testimonial is awaiting moderation.')
        return redirect('testimonials')

    return render(request, 'testimonial_details.html', {'testimonial': testimonial})

@login_required(login_url='login')
def add_testimonial(request):

    form=TestimonialForm()
    if request.method=='POST':
        form=TestimonialForm(request.POST, request.FILES)
        if form.is_valid():
            testimonial = form.save(commit=False)
            testimonial.user = request.user
            if not testimonial.name:
                testimonial.name = request.user.get_full_name() or request.user.username
            testimonial.is_approved = request.user.is_superuser
            testimonial.save()
            messages.success(request, 'Your testimonial has been submitted for review.' if not testimonial.is_approved else 'Testimonial published.')
            return redirect('testimonials')
    context={'form':form}
    return render(request,'add_testimonial.html',context)

@login_required(login_url='login')
def delete_testimonial(request, pk):
    testimonial = get_object_or_404(Testimonial, id=pk)
    if not (request.user.is_superuser or testimonial.user_id == request.user.id):
        messages.error(request, 'You do not have permission to delete this testimonial.')
        return redirect('testimonials')
    if request.method== 'POST':
        testimonial.delete()
        return redirect ('testimonials')
    return _render_delete_confirmation(
        request,
        'testimonial_delete.html',
        title='Delete this testimonial?',
        kind='Testimonial',
        name=testimonial.name,
        return_url=reverse('testimonial_details', args=[testimonial.pk]),
        details=[
            ('Rating', f'{testimonial.rating} out of 5 stars'),
            ('Related project', testimonial.project.project_title if testimonial.project_id else None),
            ('Submitted', testimonial.created_at.strftime('%B %d, %Y') if testimonial.created_at else None),
        ],
        warning='This testimonial and its moderation history will be permanently removed.',
    )

@login_required(login_url='login')
def update_testimonial(request, pk):
    testimonial=get_object_or_404(Testimonial, id=pk)
    if not (request.user.is_superuser or testimonial.user_id == request.user.id):
        messages.error(request, 'You do not have permission to update this testimonial.')
        return redirect('testimonials')
    form= TestimonialForm(instance=testimonial)
    if request.method=='POST':
        form= TestimonialForm(request.POST,request.FILES,instance=testimonial)
        if form.is_valid():
            updated = form.save(commit=False)
            if not request.user.is_superuser:
                updated.is_approved = False
                updated.is_featured = False
            updated.save()
            messages.success(request, 'Testimonial updated and sent for review.' if not request.user.is_superuser else 'Testimonial updated.')
            return redirect('testimonials')
    context={'form':form, 'testimonial': testimonial}
    return render(request,'add_testimonial.html', context)

@login_required(login_url='login')
def moderate_testimonial(request, pk):
    if not request.user.is_superuser or request.method != 'POST':
        return redirect('testimonials')
    testimonial = get_object_or_404(Testimonial, id=pk)
    action = request.POST.get('action')
    testimonial.is_approved = action == 'approve'
    testimonial.is_featured = request.POST.get('featured') == 'on' and testimonial.is_approved
    testimonial.moderation_note = request.POST.get('moderation_note', '').strip()
    testimonial.save(update_fields=['is_approved', 'is_featured', 'moderation_note', 'updated_at'])
    messages.success(request, 'Testimonial approved.' if testimonial.is_approved else 'Testimonial returned to pending review.')
    return redirect('testimonial_details', pk=pk)

@login_required(login_url='login')
def adminview(request):
    if not (request.user.is_superuser or request.user.is_staff or request.user.role in OFFICER_ROLES):
        messages.error(request, "Access restricted. You do not have permission to view the executive admin portal.")
        return redirect('dashboard')

    feedbacks = Feedback.objects.order_by('-created_at')[:10]
    updates = ProgressUpdate.objects.select_related('project', 'stage', 'reported_by').order_by('-date_reported')[:10]
    budgetings = Budget.objects.select_related('project').order_by('-last_updated')[:10]
    risks = ProjectRisk.objects.select_related('project', 'owner').order_by('-created_at')[:10]
    stakeholder = Stakeholder.objects.select_related('project').order_by('-id')[:10]
    reportedissues = ReportIssue.objects.select_related('project', 'user').order_by('-created_at')[:10]
    recent_projects = Project.objects.order_by('-created_at')[:8]

    status_totals = {
        (row['project_status'] or '').strip().lower(): row['total']
        for row in Project.objects.values('project_status').annotate(total=Count('id'))
    }
    project_stats = {
        'total': sum(status_totals.values()),
        **{
            status: status_totals.get(status, 0)
            for status, _ in Project.STATUS_CHOICES
        },
    }

    budget_rows = list(budgetings[:6])
    project_status_labels = [label for _, label in Project.STATUS_CHOICES]
    project_status_counts = [project_stats[status] for status, _ in Project.STATUS_CHOICES]
    known_statuses = {status for status, _ in Project.STATUS_CHOICES}
    unspecified_count = sum(
        count for status, count in status_totals.items()
        if status not in known_statuses
    )
    if unspecified_count:
        project_status_labels.append('Other / Unspecified')
        project_status_counts.append(unspecified_count)
    budget_labels = [
        budget.project.project_title if budget.project else 'Unassigned budget'
        for budget in budget_rows
    ]
    budget_allocated = [float(budget.allocated_amount or 0) for budget in budget_rows]
    budget_spent = [float(budget.spent_amount or 0) for budget in budget_rows]
    budget_totals = Budget.objects.aggregate(
        allocated=Sum('allocated_amount'),
        spent=Sum('spent_amount'),
    )

    context = {
        'feedbacks': feedbacks,
        'feedback_count': Feedback.objects.count(),
        'updates': updates,
        'budgetings': budgetings,
        'risks': risks,
        'stakeholder': stakeholder,
        'reportedissues': reportedissues,
        'recent_projects': recent_projects,
        'project_stats': project_stats,
        'open_issue_count': ReportIssue.objects.filter(status__in=['pending', 'investigating']).count(),
        'open_risk_count': ProjectRisk.objects.filter(status='open').count(),
        'project_status_labels': project_status_labels,
        'project_status_counts': project_status_counts,
        'budget_labels': budget_labels,
        'budget_allocated': budget_allocated,
        'budget_spent': budget_spent,
        'total_budget_allocated': budget_totals['allocated'] or Decimal('0'),
        'total_budget_spent': budget_totals['spent'] or Decimal('0'),
        'can_allocate_budget': user_has_permission(request.user, 'can_allocate_budget'),
    }
    return render(request, 'adminview.html', context)

@login_required(login_url='login')
def feedback_details(request,pk):
    feed = get_object_or_404(Feedback.objects.select_related('project'), id=pk)
    return render(request, 'feedback_details.html', {'feed': feed})

def reportedissuesdetails(request,pk):
    issues=get_object_or_404(ReportIssue.objects.prefetch_related('evidence_files__uploaded_by'),id=pk)
    return render(request,'reportedissuesdetails.html',context={'issues':issues})

@login_required(login_url='login')
def comment(request,pk):
    comments=get_object_or_404(Comment,id=pk)
    return render(request,'comments.html',context={'comments':comments})

@login_required(login_url='login')
def notifications(request):
    notifications_qs = Notification.objects.filter(user=request.user).order_by('-created_at')
    # Mark unread as read
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return render(request, 'notifications.html', {'notifications': notifications_qs})

def welcomingpage(request):
    try:
        comment = Comment.objects.all()[:5]
        projects = (
            Project.objects
            .filter(is_public=True)
            .only('project_title', 'project_description', 'images', 'cover_image', 'project_status', 'project_location', 'project_Budgeting', 'implementing_agency', 'category')
            .select_related('category')
            .annotate(
                stage_progress=Coalesce(
                    Subquery(
                        ProgressUpdate.objects.filter(project=OuterRef('pk')).order_by('-date_reported').values('progress_percentage')[:1]
                    ),
                    Value(0),
                )
            )
            .order_by('-created_at')[:6]
        )
        # Clean stray quote fragments sometimes present in stored descriptions.
        for _p in projects:
            if _p.project_description:
                _p.project_description = _p.project_description.strip().strip('"').strip()
        testimonials = Testimonial.objects.filter(is_approved=True).only('name', 'content', 'image', 'rating', 'is_featured').order_by('-is_featured', '-created_at')[:5]
        public_projects = Project.objects.filter(is_public=True)
        project_metrics = {
            'total': public_projects.count(),
            'ongoing': public_projects.filter(project_status='ongoing').count(),
            'completed': public_projects.filter(project_status='completed').count(),
            'locations': public_projects.exclude(project_location__isnull=True).exclude(project_location='').values('project_location').distinct().count(),
            'budget': public_projects.aggregate(total=Sum('project_Budgeting'))['total'] or 0,
        }

        # Categories with icons for the quick-filter chips
        categories = ProjectCategory.objects.all()[:8]

        # Featured project spotlight (most recently updated ongoing project with media)
        featured_project = (
            Project.objects
            .filter(is_public=True, project_status__in=['ongoing', 'delayed'])
            .exclude(project_title__isnull=True)
            .order_by('-progress_update')
            .first()
        )

        # Latest update ticker items
        recent_updates = (
            ProgressUpdate.objects
            .select_related('project')
            .order_by('-date_reported')[:8]
        )

        # Approved testimonials count + average rating for social proof
        rating_stats = Testimonial.objects.filter(is_approved=True).aggregate(
            count=Count('id'), avg=Avg('rating')
        )

        # Counties for the map pins
        county_projects = (
            Project.objects
            .filter(is_public=True)
            .exclude(project_location__isnull=True)
            .exclude(project_location='')
            .values('project_location')
            .annotate(n=Count('id'))
            .order_by('-n')[:10]
        )

        latest_update = public_projects.aggregate(latest=Max('progress_update'))['latest']
    except Exception:  # noqa: BLE001 — never let a DB outage take down the home page
        logger.exception("welcomingpage DB query failed; rendering with empty fallback.")
        comment = []
        projects = []
        testimonials = []
        public_projects = Project.objects.none()
        project_metrics = {
            'total': 0, 'ongoing': 0, 'completed': 0,
            'locations': 0, 'budget': 0,
        }
        categories = ProjectCategory.objects.none()
        featured_project = None
        recent_updates = []
        rating_stats = {'count': 0, 'avg': 0}
        county_projects = []
        latest_update = None

    return render(
        request,
        'welcoming page.html',
        context={
            'projects': projects, 'comment': comment, 'testimonials': testimonials,
            'project_metrics': project_metrics, 'categories': categories,
            'featured_project': featured_project, 'recent_updates': recent_updates,
            'rating_stats': rating_stats, 'county_projects': county_projects,
            'latest_update': latest_update,
        },
    )

def loginpage(request):
    next_url = request.GET.get('next') or request.POST.get('next')
    if request.method == 'POST':
        email = (request.POST.get('email') or '').strip()
        password = request.POST.get('password')

        account = User.objects.filter(email__iexact=email).first()
        if account and not account.is_active:
            return render(request, 'login.html', {
                'next': next_url,
                'login_notice': {
                    'type': 'error',
                    'title': 'Account suspended',
                    'message': 'This account is suspended. Contact a government administrator for assistance.',
                },
            })

        if account and account.role == 'contractor' and not _contractors_for_user(account).exists():
            account.is_active = False
            account.save(update_fields=['is_active'])
            return render(request, 'login.html', {
                'next': next_url,
                'login_notice': {
                    'type': 'error',
                    'title': 'Contractor access unavailable',
                    'message': 'This login no longer matches one active contractor profile. Contact a government official to resolve the contractor registry before signing in.',
                },
            })

        user = authenticate(request, email=email, password=password)

        if user is not None:
            login(request, user)
            redirect_url = (
                next_url
                if next_url and url_has_allowed_host_and_scheme(
                    next_url,
                    allowed_hosts={request.get_host()},
                    require_https=request.is_secure(),
                )
                else reverse('dashboard')
            )
            return render(request, 'login.html', {
                'next': redirect_url,
                'login_notice': {
                    'type': 'success',
                    'title': 'Login successful',
                    'message': f'Welcome back, {user.full_name}. Redirecting you to your dashboard.',
                },
            })
        else:
            return render(request, 'login.html', {
                'next': next_url,
                'login_notice': {
                    'type': 'error',
                    'title': 'Login unsuccessful',
                    'message': 'The email or password is incorrect. Please check your details and try again.',
                },
            })
    return render(request, 'login.html', {'next': next_url})


def password_reset_request(request):
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()
        user = User.objects.filter(email__iexact=email, is_active=True).first() if email else None

        if user and user.has_usable_password():
            uid = urlsafe_base64_encode(force_bytes(user.pk))
            token = default_token_generator.make_token(user)
            reset_url = request.build_absolute_uri(
                reverse('password_reset_confirm', args=[uid, token])
            )
            context = {'user': user, 'reset_url': reset_url}
            message = EmailMultiAlternatives(
                subject='Reset your GovTracker password',
                body=render_to_string('emails/password_reset.txt', context),
                to=[user.email],
            )
            message.attach_alternative(
                render_to_string('emails/password_reset.html', context),
                'text/html',
            )
            message.send(fail_silently=False)

        messages.info(request, 'If the details match an account, recovery instructions have been sent.')
        return redirect('password_reset_done')

    return render(request, 'password_reset_request.html')


def password_reset_done(request):
    return render(request, 'password_reset_done.html')


def password_reset_confirm(request, uidb64, token):
    try:
        user = User.objects.get(pk=force_str(urlsafe_base64_decode(uidb64)))
    except (TypeError, ValueError, OverflowError, User.DoesNotExist):
        user = None

    if not user or not default_token_generator.check_token(user, token):
        return render(request, 'password_reset_confirm.html', {'valid_link': False})
    if request.method == 'POST':
        password = request.POST.get('password')
        confirmation = request.POST.get('confirmation')
        if not password or password != confirmation:
            return render(request, 'password_reset_confirm.html', {
                'valid_link': True,
                'error': 'Enter matching passwords.',
            })
        try:
            validate_password(password, user)
        except ValidationError as error:
            return render(request, 'password_reset_confirm.html', {
                'valid_link': True,
                'error': ' '.join(error.messages),
            })
        user.set_password(password)
        user.save(update_fields=['password'])
        messages.success(request, 'Your password has been reset. You can now sign in.')
        return redirect('login')
    return render(request, 'password_reset_confirm.html', {'valid_link': True})

@login_required(login_url='login')
def logoutuser(request):
    logout(request)
    messages.info(request,"Its sad to see you leave, welcome again")
    return redirect('login')

def registrationpage(request):
    form = MyUserCreationForm()
    if request.method == 'POST':
        form = MyUserCreationForm(request.POST, request.FILES)
        if form.is_valid():
            user = form.save(commit=False)
            user.role = 'citizen'
            user.is_enduser = True
            user.save()
            messages.success(request, 'Account created successfully. Please sign in to continue.')
            return redirect('login')
        messages.warning(request, 'Please correct the highlighted fields and try again.')

    return render(request, 'register.html', {'form': form})


@login_required(login_url='login')
def updateprofile(request,pk):
    profiles = get_object_or_404(User, id=pk)
    if profiles.pk != request.user.pk and not has_role(request.user, OFFICER_ROLES):
        return HttpResponse('You do not have permission to edit this profile.', status=403)
    form = MyUserCreationForm(instance=profiles)
    if request.method == 'POST':
        form = MyUserCreationForm(request.POST, request.FILES, instance=profiles)
        if form.is_valid():
            form.save()
            messages.info(request,'Profile updated successfully')
            return redirect('index')

    return render(request, 'profile.html', {'form': form, 'profiles': profiles})

@login_required(login_url='login')
def deleteprofile(request, pk):
    target = get_object_or_404(User, pk=pk)
    if target.pk != request.user.pk and not has_role(request.user, USER_MANAGEMENT_ROLES):
        return HttpResponseForbidden("You do not have permission to delete this account.")
    if target.is_superuser:
        return HttpResponseForbidden("Superuser accounts cannot be deleted here.")
    if target.pk != request.user.pk and not _can_manage_user(request.user, target):
        return HttpResponseForbidden("You do not have permission to delete this account.")

    return_url = reverse('user') if has_role(request.user, USER_MANAGEMENT_ROLES) else reverse('index')
    if request.method == 'POST':
        was_self = target.pk == request.user.pk
        try:
            with transaction.atomic():
                audit(
                    request,
                    'user_deleted',
                    target,
                    changes={'email': target.email, 'role': target.role},
                )
                target.delete()
        except ProtectedError:
            messages.error(
                request,
                'This account is linked to protected records and cannot be deleted. '
                'Suspend access instead.',
            )
            return redirect(return_url)

        if was_self:
            logout(request)
            messages.success(request, 'Your account has been deleted.')
            return redirect('login')
        messages.success(request, f'{target.email} was deleted.')
        return redirect(return_url)

    display_name = target.get_full_name() or target.email or target.username
    return _render_delete_confirmation(
        request,
        'deleteprofile.html',
        title='Delete this profile?',
        kind='Profile',
        name=display_name,
        return_url=return_url,
        details=[('Email address', target.email), ('Account role', target.get_role_display() if hasattr(target, 'get_role_display') else target.role)],
        warning='This account and its personal data will be permanently removed. If you only need to prevent sign-in, suspend access from the user directory instead.',
    )



@login_required(login_url='login')
def index(request):
    ongoingcount=Project.objects.filter(project_status='ongoing').count()
    upcomingcount=Project.objects.filter(project_status='upcoming').count()
    completedcount=Project.objects.filter(project_status='completed').count()
    delayedcount=Project.objects.filter(project_status='delayed').count()
    stalledcount=Project.objects.filter(project_status='stalled').count()
    allproject=Project.objects.all().count()
    users=User.objects.all().count()
    people=User.objects.all()
    agencies=Project_Division.objects.all().count()
    projects=Project.objects.all().values('project_status').annotate(total=Count('project_status')).order_by('-total')

    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:5]
    else:
        participants = Participation.objects.filter(user=request.user).order_by('-joined_at')[:5]

    context={'ongoingcount':ongoingcount,
             'upcomingcount':upcomingcount,
             'completedcount':completedcount,
             'delayedcount':delayedcount,
            'stalledcount':stalledcount,
             'allproject':allproject,
             'users':users,
             'project':projects,
             'agencies':agencies,
             'projects':projects,
             'people':people,
             'participants':participants
             }
    return render(request,'index.html',context)


@login_required(login_url='login')
def people(request):
    query = request.GET.get('q', '').strip()
    status = request.GET.get('status', 'all')
    users = User.objects.all()
    if query:
        users = users.filter(
            Q(name__icontains=query) |
            Q(username__icontains=query) |
            Q(email__icontains=query) |
            Q(organization__icontains=query)
        )
    if status == 'active':
        users = users.filter(is_active=True)
    elif status == 'inactive':
        users = users.filter(is_active=False)
    else:
        status = 'all'

    users = users.order_by('-date_joined', '-pk')
    page_obj = Paginator(users, 12).get_page(request.GET.get('page'))
    can_manage_users = has_role(request.user, USER_MANAGEMENT_ROLES)
    manageable_user_ids = [
        user.pk for user in page_obj.object_list
        if can_manage_users and _can_manage_user(request.user, user)
    ]
    context = {
        'pp': page_obj,
        'page_obj': page_obj,
        'is_paginated': page_obj.has_other_pages(),
        'query': query,
        'status': status,
        'total_users': User.objects.count(),
        'active_users': User.objects.filter(is_active=True).count(),
        'inactive_users': User.objects.filter(is_active=False).count(),
        'can_manage_users': can_manage_users,
        'manageable_user_ids': manageable_user_ids,
    }
    return render(request, 'users.html', context)


def _can_manage_user(actor, target):
    if target.is_superuser:
        return False
    if target.pk == actor.pk:
        return True
    privileged_roles = {'admin', 'official', 'auditor', 'manager', 'staff'}
    if target.is_staff or target.role in privileged_roles:
        return actor.is_superuser or actor.role == 'admin'
    return True


@login_required(login_url='login')
@role_required(*USER_MANAGEMENT_ROLES)
def edit_user(request, pk):
    target = get_object_or_404(User, pk=pk)
    if not _can_manage_user(request.user, target):
        return HttpResponseForbidden("You do not have permission to edit this account.")

    old_values = {
        field: getattr(target, field)
        for field in ('name', 'email', 'phone_number', 'organization', 'role')
    }
    can_manage_officer_roles = request.user.is_superuser or request.user.role == 'admin'
    form = UserManagementForm(
        request.POST or None,
        instance=target,
        can_manage_officer_roles=can_manage_officer_roles,
    )
    if request.method == 'POST' and form.is_valid():
        with transaction.atomic():
            updated_user = form.save()
            changes = {
                field: {'from': old_values[field], 'to': getattr(updated_user, field)}
                for field in old_values
                if old_values[field] != getattr(updated_user, field)
            }
            if changes:
                audit(request, 'user_updated', updated_user, changes=changes)
        messages.success(request, f'{updated_user.email} was updated.')
        return redirect('user')

    return render(request, 'user_edit.html', {
        'form': form,
        'target_user': target,
        'can_manage_officer_roles': can_manage_officer_roles,
    })


@login_required(login_url='login')
@role_required(*USER_MANAGEMENT_ROLES)
@require_POST
def toggle_user_access(request, pk):
    target = get_object_or_404(User, pk=pk)
    if target.pk == request.user.pk or not _can_manage_user(request.user, target):
        return HttpResponseForbidden("You do not have permission to change this account's access.")

    with transaction.atomic():
        target.is_active = not target.is_active
        target.save(update_fields=['is_active', 'updated'])
        action = 'user_access_reactivated' if target.is_active else 'user_access_suspended'
        audit(request, action, target, changes={'is_active': target.is_active})
    state = 'reactivated' if target.is_active else 'suspended'
    messages.success(request, f'{target.email} access was {state}.')
    return redirect('user')

def sidebar(request):
    return render(request,'sidebar.html')

def header(request):
    return render(request,'header.html')

@login_required(login_url='login')
def jobApplication(request):
    return render(request,'job.html')

@login_required(login_url='login')
def feedback(request):
    form = FeedbackForm()
    if request.method == 'POST':
        form = FeedbackForm(request.POST)
        if form.is_valid():
            form.save()
            messages.success(request, 'Thank you. Your feedback has been submitted.')
            return redirect('feedback')

    return render(request, 'feedback.html', {'form': form})




@login_required(login_url='login')
@role_required('official', 'admin')
def CreateProject(request):
    form = ProjectCreationForm()
    if request.method == 'POST':
        form = ProjectCreationForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                project = form.save(commit=False)
                project.created_by = request.user
                # Registration/publication starts a project's public lifecycle.
                project.project_status = 'upcoming' if project.is_public else 'draft'
                project.full_clean()
                project.save()
                form.save_m2m()
                _ensure_standard_project_stages(project)
                _store_project_evidence_images(
                    project, request.user, form.cleaned_data['evidence_images']
                )
                generate_project_analyses(project, requested_by=request.user)
                messages.success(request, f"Project '{project.project_title}' created successfully.")
                return redirect('projectoverview')
            except ValidationError as e:
                for field, errs in e.message_dict.items():
                    form.add_error(field if field != '__all__' else None, errs)
            except Exception as e:
                messages.error(request, f"Unexpected error while saving: {e}")
        else:
            messages.error(request, "Please fix the errors below and try again.")
            # Log field errors so they are visible in the console during debugging
            for field, errs in form.errors.items():
                messages.error(request, f"{field}: {', '.join(errs)}")
    context = {'form': form}
    return render(request, 'project_form.html', context)

@login_required(login_url='login')
@role_required(*PROJECT_ROLES)
def updateProject(request,pk):
    project=Project.objects.get(id= pk)
    form= ProjectCreationForm(instance=project)
    if request.method=='POST':
        form= ProjectCreationForm(request.POST,request.FILES,instance=project)
        if form.is_valid():
            ProjectBaseline.objects.get_or_create(
                project=project,
                defaults={
                    'approved_budget': project.project_Budgeting,
                    'approved_start_date': project.start_date,
                    'approved_end_date': project.end_date,
                    'approved_by': project.created_by,
                },
            )
            protected_fields = {
                'project_Budgeting', 'start_date', 'end_date',
            } & set(form.changed_data)
            if protected_fields:
                form.add_error(
                    None,
                    'Budget and schedule changes must be submitted as a proposal and approved before they take effect.',
                )
            else:
                form.save()
                _store_project_evidence_images(
                    project, request.user, form.cleaned_data['evidence_images']
                )
                refresh_project_status(project, actor=request.user, source='manual')
                generate_project_analyses(project, requested_by=request.user)
                return redirect('projectoverview')
    context={'form':form}
    return render(request,'project_form.html', context)


def _store_project_evidence_images(project, uploaded_by, images):
    """Store each uploaded project photo as its own auditable media record."""
    for position, image in enumerate(images, start=1):
        Media.objects.create(
            project=project,
            file=image,
            media_type='image',
            caption=f'Project evidence photo {position}',
            uploaded_by=uploaded_by,
        )


def _ensure_standard_project_stages(project):
    """Give every project a complete, ordered delivery roadmap once."""
    for order, (stage_name, _label) in enumerate(ProjectStage.STAGES, start=1):
        ProjectStage.objects.get_or_create(
            project=project,
            stage_name=stage_name,
            defaults={'order': order, 'status': 'not_started'},
        )


def _sync_stage_after_milestone(milestone):
    """A stage is complete only when its tracked deliverables are complete."""
    if not milestone.stage_id:
        return
    stage = milestone.stage
    if stage.sync_progress_from_milestones():
        stage.save()

@login_required(login_url='login')
@role_required(*DELETE_ROLES)  # admin / superuser only
def deleteProject(request, pk):
    project = Project.objects.filter(id=pk).first()
    if project is None:
        messages.error(request, 'Project not found.')
        return redirect('projectoverview')
    if request.method == 'POST':
        title = project.project_title or f'Project #{project.pk}'
        audit(request, 'deleted', project, project=project, changes={'title': title})
        notify(request.user, 'system', 'Project deleted', f'You deleted the project "{title}" (#{project.pk}).', link='/projectoverview/')
        project.delete()
        messages.success(request, f'Project "{title}" was permanently deleted.')
        return redirect('projectoverview')
    return _render_delete_confirmation(
        request,
        'delete.html',
        title='Delete this project?',
        kind='Project',
        name=project.project_title or project.reference_code,
        return_url=reverse('projectoverview'),
        details=[
            ('Reference', project.reference_code),
            ('Status', project.get_project_status_display() if project.project_status else None),
            ('Location', project.project_location),
            ('Implementing agency', project.implementing_agency),
        ],
        warning='The project and its associated records may also be permanently removed.',
    )

@login_required(login_url='login')
def BudgetAnalysis(request):
    projects = Project.objects.all()
    budgets = Budget.objects.select_related('project', 'project__project_division').all()
    expenses = ProjectExpense.objects.select_related('project').all()

    # Financial Metrics
    total_allocated_budget = Budget.objects.aggregate(Sum('allocated_amount'))['allocated_amount__sum'] or Decimal('0.00')
    if not total_allocated_budget:
        total_allocated_budget = Project.objects.aggregate(Sum('project_Budgeting'))['project_Budgeting__sum'] or Decimal('0.00')

    total_spent_budget = Budget.objects.aggregate(Sum('spent_amount'))['spent_amount__sum'] or Decimal('0.00')
    total_expense_sum = expenses.aggregate(Sum('amount'))['amount__sum'] or Decimal('0.00')
    total_spent = max(total_spent_budget, total_expense_sum)

    total_remaining = total_allocated_budget - total_spent
    overall_utilization = round(float((total_spent / total_allocated_budget) * 100), 1) if total_allocated_budget else 0.0

    # Division / Sector Allocation Analysis
    division_data = []
    divisions = Project_Division.objects.all()
    for div in divisions:
        div_projects = projects.filter(project_division=div)
        div_allocated = div_projects.aggregate(Sum('project_Budgeting'))['project_Budgeting__sum'] or Decimal('0.00')
        div_spent = div_projects.aggregate(Sum('amount_spent'))['amount_spent__sum'] or Decimal('0.00')
        div_utilization = round(float((div_spent / div_allocated) * 100), 1) if div_allocated else 0.0
        division_data.append({
            'name': getattr(div, 'name', str(div)),
            'project_count': div_projects.count(),
            'allocated': div_allocated,
            'spent': div_spent,
            'remaining': div_allocated - div_spent,
            'utilization': div_utilization
        })

    # Expense Category Breakdown
    category_choices = ProjectExpense.CATEGORY_CHOICES
    category_breakdown = []
    for cat_code, cat_label in category_choices:
        cat_amount = expenses.filter(category=cat_code).aggregate(Sum('amount'))['amount__sum'] or Decimal('0.00')
        category_breakdown.append({
            'code': cat_code,
            'label': cat_label,
            'amount': cat_amount
        })

    # Top Funded Projects
    top_projects = projects.order_by('-project_Budgeting')[:10]

    # At-risk projects (utilization >= 85% or spent > budget)
    at_risk_projects = []
    for p in projects:
        if p.project_Budgeting and p.amount_spent:
            pct = (p.amount_spent / p.project_Budgeting) * 100
            if pct >= 85:
                at_risk_projects.append({
                    'project': p,
                    'utilization': round(float(pct), 1),
                    'status': 'Overrun Risk' if pct > 100 else 'High Utilization'
                })

    # JS Charts Data
    project_labels = [p.project_title[:20] for p in top_projects]
    project_allocated = [float(p.project_Budgeting or 0) for p in top_projects]
    project_spent = [float(p.amount_spent or 0) for p in top_projects]

    cat_labels = [c['label'] for c in category_breakdown]
    cat_amounts = [float(c['amount']) for c in category_breakdown]

    context = {
        'total_allocated': total_allocated_budget,
        'total_spent': total_spent,
        'total_remaining': total_remaining,
        'overall_utilization': overall_utilization,
        'division_data': division_data,
        'category_breakdown': category_breakdown,
        'top_projects': top_projects,
        'at_risk_projects': at_risk_projects,
        'project_labels': project_labels,
        'project_allocated': project_allocated,
        'project_spent': project_spent,
        'cat_labels': cat_labels,
        'cat_amounts': cat_amounts,
        'budgets': budgets,
    }
    return render(request, 'budgetanalysis.html', context)

@login_required(login_url='login')
def PerfomanceMetrix(request):
    return render(request,'perfomancematrix.html')


@login_required(login_url='login')
def completed(request):
    q = request.GET.get('q', '').strip()
    location = request.GET.get('location', '').strip()

    projects_qs = Project.objects.filter(project_status__iexact='completed').select_related('district', 'category', 'project_division')

    if q:
        projects_qs = projects_qs.filter(
            Q(project_title__icontains=q) |
            Q(project_description__icontains=q) |
            Q(project_location__icontains=q) |
            Q(implementing_agency__icontains=q) |
            Q(reference_code__icontains=q)
        )

    if location:
        projects_qs = projects_qs.filter(project_location__icontains=location)

    projects_qs = projects_qs.order_by('-updated_at', '-id')

    locations = Project.objects.filter(project_status='completed').exclude(
        project_location__isnull=True
    ).exclude(project_location='').values_list('project_location', flat=True).distinct()

    from django.db.models import DecimalField
    dec = DecimalField(max_digits=15, decimal_places=2)
    completed_aggs = Project.objects.filter(project_status='completed').aggregate(
        total_budget=Coalesce(Sum('project_Budgeting'), models.Value(0, output_field=dec)),
        total_spent=Coalesce(Sum('amount_spent'), models.Value(0, output_field=dec)),
        overdue=Count('id', filter=Q(end_date__lt=django_timezone.now().date(), actual_end_date__isnull=True)),
        featured=Count('id', filter=Q(is_featured=True)),
    )
    total_budget = completed_aggs['total_budget']
    total_spent = completed_aggs['total_spent']
    budget_utilization = round((total_spent / total_budget) * 100, 1) if total_budget else 0
    overdue_count = completed_aggs['overdue']
    featured_count = completed_aggs['featured']
    today = django_timezone.now().date()

    paginator = Paginator(projects_qs, 6)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'projects': page_obj,
        'q': q,
        'query': q,
        'locations': locations,
        'selected_location': location,
        'total_count': paginator.count,
        'total_budget': total_budget,
        'total_spent': total_spent,
        'budget_utilization': budget_utilization,
        'overdue_count': overdue_count,
        'featured_count': featured_count,
        'today': today,
    }
    return render(request, 'completed.html', context)


@login_required(login_url='login')
def delayed(request):
    q = request.GET.get('q', '').strip()
    location = request.GET.get('location', '').strip()

    delaying_qs = Project.objects.filter(
        project_status__iexact='delayed'
    ).select_related('district', 'category', 'project_division')

    if q:
        delaying_qs = delaying_qs.filter(
            Q(project_title__icontains=q) |
            Q(project_description__icontains=q) |
            Q(project_location__icontains=q) |
            Q(implementing_agency__icontains=q) |
            Q(reference_code__icontains=q)
        )

    if location:
        delaying_qs = delaying_qs.filter(project_location__icontains=location)

    delaying_qs = delaying_qs.order_by('-updated_at', '-id')

    # Summary values follow the active search and location filters.
    total_delayed = delaying_qs.count()
    progress_count = ProgressUpdate.objects.filter(
        project__in=delaying_qs
    ).values('project_id').distinct().count()
    total_budget_delayed = delaying_qs.aggregate(total=Sum('project_Budgeting'))['total'] or 0

    locations = Project.objects.filter(project_status__iexact='delayed').exclude(
        project_location__isnull=True
    ).exclude(project_location='').values_list('project_location', flat=True).distinct()

    paginator = Paginator(delaying_qs, 6)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    page_projects = list(page_obj.object_list)
    project_ids = [project.pk for project in page_projects]
    latest_progress_by_project = {}
    for update in ProgressUpdate.objects.filter(
        project_id__in=project_ids
    ).order_by('project_id', '-date_reported', '-id').values('project_id', 'progress_percentage'):
        latest_progress_by_project.setdefault(update['project_id'], update['progress_percentage'])
    stage_progress_by_project = {
        row['project_id']: round(row['progress'] or 0)
        for row in ProjectStage.objects.filter(project_id__in=project_ids)
        .values('project_id')
        .annotate(progress=Avg('progress_percentage'))
    }
    for project in page_projects:
        project.tracking_progress = latest_progress_by_project.get(
            project.pk, stage_progress_by_project.get(project.pk, 0)
        )

    if request.GET.get('format') == 'json':
        response = JsonResponse({
            'total_delayed': total_delayed,
            'progress_count': progress_count,
            'total_budget_delayed': str(total_budget_delayed),
            'rows': [{
                'id': project.pk,
                'title': project.project_title or 'Untitled project',
                'description': project.project_description or '',
                'location': project.project_location or 'Location not set',
                'budget': str(project.project_Budgeting) if project.project_Budgeting is not None else '',
                'progress': project.tracking_progress,
                'end_date': project.end_date.isoformat() if project.end_date else '',
                'status': project.get_project_status_display(),
                'image': project.cover_image.url if project.cover_image else (
                    project.images.url if project.images else ''
                ),
                'details_url': reverse('project_details', args=[project.pk]),
            } for project in page_projects],
        })
        response['Cache-Control'] = 'no-store'
        return response

    context = {
        'delaying': page_obj,
        'projects': page_obj,
        'q': q,
        'query': q,
        'locations': locations,
        'selected_location': location,
        'total_delayed': total_delayed,
        'progress_count': progress_count,
        'total_budget_delayed': total_budget_delayed,
    }
    return render(request, 'delayed.html', context)


@login_required(login_url='login')
def delayedstatus(request, pk):
    target_project = get_object_or_404(Project, id=pk)
    projects = [target_project]
    form = participationForm()

    if request.method == 'POST':
        form = participationForm(request.POST)
        if form.is_valid():
            participation = form.save(commit=False)
            participation.user = request.user
            participation.project = target_project
            participation.save()
            messages.success(request, f"Feedback submitted for '{target_project.project_title}'.")
            return redirect('delayed')

    context = {
        'projects': projects,
        'project': target_project,
        'project_status': target_project.project_status,
        'today': django_timezone.now().date(),
        'form': form,
        **_status_progress_context(target_project),
    }
    return render(request, 'statuses.html', context)



@login_required(login_url='login')
def teams(request):
    tim=Team.objects.all()
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:5]
    else:
        participants = Participation.objects.filter(user=request.user)

    context={
        'tim': tim,
        'participants': participants,
        'total_members': tim.count(),
        'total_roles': tim.values('role').distinct().count(),
        'total_projects': Project.objects.count(),
        'total_users': User.objects.count(),
    }
    return render(request,'team.html',context)

@login_required(login_url='login')
def add_team(request):
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:5]
    else:
        participants = Participation.objects.filter(user=request.user)

    form=TeamsForm()
    if request.method=='POST':
        form=TeamsForm(request.POST,request.FILES)
        if form.is_valid():
            form.save()
            messages.success(request, 'Team member added successfully!')
            return redirect('team')
    return render(request,'add_team.html',context={'form':form,'participants':participants})

@login_required(login_url='login')
def update_team(request,pk):
    tim=get_object_or_404(Team,pk=pk)
    form=TeamsForm(instance=tim)
    if request.method=='POST':
        form=TeamsForm(request.POST,request.FILES,instance=tim)
        if form.is_valid():
            form.save()
            messages.success(request, 'Team member updated successfully!')
            return redirect('team')
    context={'tim':tim, 'form':form}
    return render(request,'update_team.html',context)

@login_required(login_url='login')
def delete_team(request,pk):
    deletetim=get_object_or_404(Team,pk=pk)
    if request.method=='POST':
        deletetim.delete()
        messages.success(request, 'Team member deleted successfully!')
        return redirect('team')
    return _render_delete_confirmation(
        request,
        'delete_team.html',
        title='Delete this team member?',
        kind='Team member',
        name=deletetim.name,
        return_url=reverse('team'),
        details=[('Role', deletetim.role)],
        warning='This team member will be permanently removed from the directory.',
    )

@login_required(login_url='login')
def teams_details(request,pk):
    details=get_object_or_404(Team,id=pk)
    form=TeamsForm(instance=details)
    if request.method=='POST':
        form=TeamsForm(request.POST,request.FILES,instance=details)
        if form.is_valid():
            form.save()
            messages.success(request, 'Team member updated successfully!')
            return redirect('team')
    context={
           'details':details,
           'form':form
        }
    return render(request, 'teams_details.html',context)



@login_required(login_url='login')
def project_overview(request):
    q = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    priority_filter = request.GET.get('priority', '').strip()

    projects = Project.objects.filter(
        Q(project_title__icontains=q) |
        Q(project_description__icontains=q) |
        Q(project_status__icontains=q) |
        Q(implementing_agency__icontains=q)
    )

    if status_filter:
        projects = projects.filter(project_status=status_filter)

    if priority_filter:
        projects = projects.filter(priority=priority_filter)

    projects = projects.order_by('-id')

    paginator = Paginator(projects, 6)  # number per page
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    # Summary statistics for the overview dashboard
    total_projects = Project.objects.all().count()
    ongoing_count = Project.objects.filter(project_status='ongoing').count()
    upcoming_count = Project.objects.filter(project_status='upcoming').count()
    completed_count = Project.objects.filter(project_status='completed').count()
    delayed_count = Project.objects.filter(project_status='delayed').count()
    stalled_count = Project.objects.filter(project_status='stalled').count()
    draft_count = Project.objects.filter(project_status='draft').count()
    suspended_count = Project.objects.filter(project_status='suspended').count()
    cancelled_count = Project.objects.filter(project_status='cancelled').count()

    status_counts = {
        status: Project.objects.filter(project_status=status).count()
        for status, _label in Project.STATUS_CHOICES
    }

    total_budget = Project.objects.aggregate(total=Sum('project_Budgeting'))['total'] or 0
    total_spent = Project.objects.aggregate(total=Sum('amount_spent'))['total'] or 0

    # Locations for the recent projects sidebar
    projects_by_location = (
        Project.objects.exclude(project_location__isnull=True)
        .exclude(project_location='')
        .values('project_location')
        .annotate(total=Count('id'))
        .order_by('-total')[:6]
    )

    # Recent & attention projects
    recent_projects = Project.objects.order_by('-created_at')[:5]
    attention_projects = Project.objects.filter(
        Q(project_status__in=['delayed', 'suspended']) |
        Q(end_date__lt=datetime.now().date(), project_status__in=['ongoing', 'upcoming'])
    ).order_by('end_date')[:4]

    # Query string that preserves the active filters (used in pagination links)
    base_params = []
    if q:
        base_params.append(f"q={quote(q)}")
    if status_filter:
        base_params.append(f"status={quote(status_filter)}")
    if priority_filter:
        base_params.append(f"priority={quote(priority_filter)}")
    base_query = "&".join(base_params)

    context = {
        "projects": page_obj,
        "total_projects": total_projects,
        "ongoing_count": ongoing_count,
        "upcoming_count": upcoming_count,
        "completed_count": completed_count,
        "delayed_count": delayed_count,
        "stalled_count": stalled_count,
        "draft_count": draft_count,
        "suspended_count": suspended_count,
        "cancelled_count": cancelled_count,
        "status_counts": status_counts,
        "total_budget": total_budget,
        "total_spent": total_spent,
        "budget_remaining": total_budget - total_spent,
        "budget_utilization": round(float(total_spent / total_budget * 100), 1) if total_budget else 0,
        "projects_by_location": projects_by_location,
        "recent_projects": recent_projects,
        "attention_projects": attention_projects,
        "status_filter": status_filter,
        "priority_filter": priority_filter,
        "q": q,
        "base_query": base_query,
        "status_choices": Project.STATUS_CHOICES,
        "priority_choices": Project.PRIORITY_CHOICES,
    }

    return render(request, "overview.html", context)


@login_required(login_url='login')
def project_details(request,pk):
    project= Project.objects.get(id=pk)
    form= ProjectCreationForm(instance=project)
    if request.method=='POST':
        form= ProjectCreationForm(request.POST,request.FILES,instance=project)
        if form.is_valid():
            form.save()
            refresh_project_status(project, actor=request.user, source='manual')
            return redirect('projectoverview')
    context={'form':form}
    return render(request,'project_details.html', context)

@login_required(login_url='login')
@login_required(login_url='login')
def ongoing(request):
    q = request.GET.get('q', '').strip()
    location = request.GET.get('location', '').strip()

    projects_qs = Project.objects.filter(project_status__iexact='ongoing').select_related('district', 'category', 'project_division')

    if q:
        projects_qs = projects_qs.filter(
            Q(project_title__icontains=q) |
            Q(project_description__icontains=q) |
            Q(project_location__icontains=q) |
            Q(implementing_agency__icontains=q) |
            Q(reference_code__icontains=q)
        )

    if location:
        projects_qs = projects_qs.filter(project_location__icontains=location)

    projects_qs = projects_qs.order_by('-start_date', '-id')

    locations = Project.objects.filter(project_status='ongoing').exclude(
        project_location__isnull=True
    ).exclude(project_location='').values_list('project_location', flat=True).distinct()

    paginator = Paginator(projects_qs, 6)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'projects': page_obj,
        'q': q,
        'query': q,
        'locations': locations,
        'selected_location': location,
        'total_count': paginator.count,
    }
    return render(request, 'ongoing.html', context)


@login_required(login_url='login')
def upcoming(request):
    q = request.GET.get('q', '').strip()
    location = request.GET.get('location', '').strip()

    projects_qs = Project.objects.filter(project_status__iexact='upcoming').select_related('district', 'category', 'project_division')

    if q:
        projects_qs = projects_qs.filter(
            Q(project_title__icontains=q) |
            Q(project_description__icontains=q) |
            Q(project_location__icontains=q) |
            Q(implementing_agency__icontains=q) |
            Q(reference_code__icontains=q)
        )

    if location:
        projects_qs = projects_qs.filter(project_location__icontains=location)

    projects_qs = projects_qs.order_by('-start_date', '-id')

    locations = Project.objects.filter(project_status='upcoming').exclude(
        project_location__isnull=True
    ).exclude(project_location='').values_list('project_location', flat=True).distinct()

    paginator = Paginator(projects_qs, 6)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'projects': page_obj,
        'q': q,
        'query': q,
        'locations': locations,
        'selected_location': location,
        'total_count': paginator.count,
    }
    return render(request, 'upcoming.html', context)


@login_required(login_url='login')
def stalled(request):
    return _render_status_page(request, 'stalled', 'Stalled Projects Dashboard')


@login_required(login_url='login')
def cancelled(request):
    return _render_status_page(request, 'cancelled', 'Cancelled Projects Dashboard')


@login_required(login_url='login')
def suspended(request):
    return _render_status_page(request, 'suspended', 'Suspended Projects Dashboard')


@login_required(login_url='login')
def draft(request):
    return _render_status_page(request, 'draft', 'Draft Projects Dashboard')


def _render_status_page(request, status_code, title_text):
    q = request.GET.get('q', '').strip()
    location = request.GET.get('location', '').strip()

    projects_qs = Project.objects.filter(project_status__iexact=status_code).select_related('district', 'category', 'project_division')

    if q:
        projects_qs = projects_qs.filter(
            Q(project_title__icontains=q) |
            Q(project_description__icontains=q) |
            Q(project_location__icontains=q) |
            Q(implementing_agency__icontains=q) |
            Q(reference_code__icontains=q)
        )

    if location:
        projects_qs = projects_qs.filter(project_location__icontains=location)

    projects_qs = projects_qs.order_by('-start_date', '-id')

    # ── Aggregate statistics for the dashboard header ──
    from datetime import date
    base_qs = Project.objects.filter(project_status__iexact=status_code)
    fin = base_qs.aggregate(
        total_budget=Sum('project_Budgeting'),
        total_spent=Sum('amount_spent'),
    )
    total_budget = fin['total_budget'] or 0
    total_spent = fin['total_spent'] or 0
    budget_utilization = round(float(total_spent) / float(total_budget) * 100, 1) if total_budget else 0
    overdue_count = base_qs.filter(end_date__lt=date.today()).exclude(
        project_status__in=['completed', 'cancelled']).count()
    featured_count = base_qs.filter(is_featured=True).count()

    locations = Project.objects.filter(project_status__iexact=status_code).exclude(
        project_location__isnull=True
    ).exclude(project_location='').values_list('project_location', flat=True).distinct()

    paginator = Paginator(projects_qs, 6)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    context = {
        'projects': page_obj,
        'q': q,
        'query': q,
        'locations': locations,
        'selected_location': location,
        'total_count': paginator.count,
        'project_status': status_code,
        'status_code': status_code,
        'status_title': title_text,
        'today': date.today(),
    }
    return render(request, 'statuses.html', context)

@login_required(login_url='login')
def project(request):
    query = (request.GET.get('q') or '').strip()
    selected_status = (request.GET.get('status') or '').lower()
    projects = Project.objects.select_related('district', 'category').order_by('-updated_at')
    if query:
        projects = projects.filter(
            Q(project_title__icontains=query)
            | Q(reference_code__icontains=query)
            | Q(project_location__icontains=query)
            | Q(implementing_agency__icontains=query)
        )
    if selected_status in dict(Project.STATUS_CHOICES):
        projects = projects.filter(project_status=selected_status)

    status_counts = {
        status: Project.objects.filter(project_status=status).count()
        for status, _label in Project.STATUS_CHOICES
    }
    financials = Project.objects.aggregate(
        total_budget=Sum('project_Budgeting'),
        total_spent=Sum('amount_spent'),
    )
    total_budget = financials['total_budget'] or 0
    total_spent = financials['total_spent'] or 0
    paginator = Paginator(projects, 9)
    page_obj = paginator.get_page(request.GET.get('page'))
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:5]
    else:
        participants = Participation.objects.filter(user=request.user)

    context = {
        'projects': page_obj,
        'participants': participants,
        'status_counts': status_counts,
        'total_projects': sum(status_counts.values()),
        'total_budget': total_budget,
        'total_spent': total_spent,
        'total_remaining': total_budget - total_spent,
        'budget_utilization': round(float(total_spent / total_budget * 100), 1) if total_budget else 0,
        'selected_status': selected_status,
        'query': query,
    }
    return render(request, "project.html",context)

@login_required(login_url='login')
def UpcomingStatuses(request, pk):
    target_project = get_object_or_404(Project, id=pk)
    projects = [target_project]
    participants = get_participants_for_request(request, limit=5)
    form = participationForm()

    if request.method == 'POST':
        form = participationForm(request.POST)
        if form.is_valid():
            participation = form.save(commit=False)
            participation.user = request.user
            participation.project = target_project
            participation.save()
            messages.success(request, f"Feedback submitted for '{target_project.project_title}'.")
            return redirect('upcoming')

    context = {
        'projects': projects,
        'project': target_project,
        'project_status': target_project.project_status,
        'Participants': participants,
        'today': django_timezone.now().date(),
        'form': form,
        **_status_progress_context(target_project),
    }
    return render(request, 'statuses.html', context)


@login_required(login_url='login')
def CompletedStatuses(request, pk):
    target_project = get_object_or_404(Project, id=pk)
    projects = [target_project]
    participants = get_participants_for_request(request, limit=5)
    form = participationForm()

    if request.method == 'POST':
        form = participationForm(request.POST)
        if form.is_valid():
            participation = form.save(commit=False)
            participation.user = request.user
            participation.project = target_project
            participation.save()
            messages.success(request, f"Feedback submitted for '{target_project.project_title}'.")
            return redirect('completed')

    completed_qs = Project.objects.filter(project_status='completed')
    total_budget = completed_qs.aggregate(t=Sum('project_Budgeting'))['t'] or 0
    total_spent = completed_qs.aggregate(t=Sum('amount_spent'))['t'] or 0
    budget_utilization = round((total_spent / total_budget) * 100, 1) if total_budget else 0
    overdue_count = completed_qs.filter(
        end_date__lt=django_timezone.now().date(),
        actual_end_date__isnull=True,
    ).count()
    locations = completed_qs.exclude(project_location__isnull=True).exclude(
        project_location=''
    ).values_list('project_location', flat=True).distinct()

    context = {
        'projects': projects,
        'project': target_project,
        'project_status': target_project.project_status,
        'status_title': 'Completed Projects',
        'total_count': 1,
        'total_budget': total_budget,
        'total_spent': total_spent,
        'budget_utilization': budget_utilization,
        'overdue_count': overdue_count,
        'locations': locations,
        'Participants': participants,
        'today': django_timezone.now().date(),
        'form': form,
        **_status_progress_context(target_project),
    }
    return render(request, 'statuses.html', context)


@login_required(login_url='login')
def OngoingStatuses(request, pk):
    target_project = get_object_or_404(Project, id=pk)
    projects = [target_project]
    participants = get_participants_for_request(request, limit=5)
    form = participationForm()

    if request.method == 'POST':
        form = participationForm(request.POST)
        if form.is_valid():
            participation = form.save(commit=False)
            participation.user = request.user
            participation.project = target_project
            participation.save()
            messages.success(request, f"Feedback submitted for '{target_project.project_title}'.")
            return redirect('ongoing')

    context = {
        'projects': projects,
        'project': target_project,
        'project_status': target_project.project_status,
        'Participants': participants,
        'today': django_timezone.now().date(),
        'form': form,
        **_status_progress_context(target_project),
    }
    return render(request, 'statuses.html', context)

@login_required(login_url='login')
def divisionform(request):
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    form = ProjectDivisionForm()
    if request.method == 'POST':
        form = ProjectDivisionForm(request.POST, request.FILES)
        if form.is_valid():
            division = form.save()
            audit(request, 'created', division, changes={'name': str(division)})
            messages.success(request, f"Project Division '{division}' created successfully!")
            return redirect('division_details')
    context = {'form': form, 'participants': participants}
    return render(request, 'division.html', context)


@login_required(login_url='login')
def Division_details(request):
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    query = request.GET.get('q', '').strip()
    selected_type = request.GET.get('type', '').strip()

    divisions = Project_Division.objects.select_related('project_type', 'head_user').prefetch_related('project_name')

    if query:
        divisions = divisions.filter(
            Q(name__icontains=query) |
            Q(code__icontains=query) |
            Q(description__icontains=query) |
            Q(head_of_division__icontains=query)
        )

    if selected_type and selected_type.isdigit():
        divisions = divisions.filter(project_type_id=int(selected_type))

    total_divisions = divisions.count()
    active_divisions = divisions.filter(is_active=True).count()
    project_types = Project_type.objects.order_by('name')

    total_allocated = sum([float(d.total_budget_allocated or 0) for d in divisions])
    total_spent = sum([float(d.total_budget_spent or 0) for d in divisions])

    context = {
        'divisions': divisions,
        'participants': participants,
        'query': query,
        'selected_type': selected_type,
        'project_types': project_types,
        'total_divisions': total_divisions,
        'active_divisions': active_divisions,
        'total_allocated': total_allocated,
        'total_spent': total_spent,
    }
    return render(request, 'division_details.html', context)


@login_required(login_url='login')
def Division_view(request, pk):
    division = get_object_or_404(
        Project_Division.objects.select_related('project_type', 'head_user').prefetch_related('project_name'),
        id=pk
    )
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    assigned_projects = division.project_name.select_related('district', 'category').all()

    total_projects = assigned_projects.count()
    ongoing_count = assigned_projects.filter(project_status='ongoing').count()
    completed_count = assigned_projects.filter(project_status='completed').count()
    delayed_count = assigned_projects.filter(project_status='delayed').count()
    upcoming_count = assigned_projects.filter(project_status='upcoming').count()

    total_allocated = float(division.total_budget_allocated or 0)
    total_spent = float(division.total_budget_spent or 0)
    remaining_budget = total_allocated - total_spent
    utilization_rate = division.utilization_rate

    context = {
        'division': division,
        'participants': participants,
        'assigned_projects': assigned_projects,
        'total_projects': total_projects,
        'ongoing_count': ongoing_count,
        'completed_count': completed_count,
        'delayed_count': delayed_count,
        'upcoming_count': upcoming_count,
        'total_allocated': total_allocated,
        'total_spent': total_spent,
        'remaining_budget': remaining_budget,
        'utilization_rate': utilization_rate,
    }
    return render(request, 'division_view.html', context)


@login_required(login_url='login')
def edit_division(request, pk):
    editdivision = get_object_or_404(Project_Division, id=pk)
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    form = ProjectDivisionForm(instance=editdivision)
    if request.method == 'POST':
        form = ProjectDivisionForm(request.POST, request.FILES, instance=editdivision)
        if form.is_valid():
            division = form.save()
            audit(request, 'updated', division, changes={'name': str(division)})
            messages.success(request, f"Project Division '{division}' updated successfully!")
            return redirect('division_details')

    context = {'form': form, 'division': editdivision, 'participants': participants}
    return render(request, 'division.html', context)


@login_required(login_url='login')
def delete_division(request, pk):
    division = get_object_or_404(Project_Division, id=pk)
    if request.method == 'POST':
        name = str(division)
        audit(request, 'deleted', division, changes={'name': name})
        division.delete()
        messages.success(request, f"Project Division '{name}' deleted successfully!")
        return redirect('division_details')

    return _render_delete_confirmation(
        request,
        'delete/delete_division.html',
        title='Delete this division?',
        kind='Project division',
        name=str(division),
        return_url=reverse('division_details'),
        details=[
            ('Division code', division.code),
            ('Head of division', division.head_of_division),
            ('Office location', division.office_location),
        ],
        warning='This division and its associated configuration will be permanently removed.',
    )


@login_required(login_url='login')
def ProjectTypes(request):
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    ptypes=Project_type.objects.all()


    context={'participants':participants, 'ptypes':ptypes}
    return render(request,'projectType.html',context)


@login_required(login_url='login')
def ptypes(request):
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    form=ProjectTypeForm()
    if request.method=='POST':
        form=ProjectTypeForm(request.POST,request.FILES)
        if form.is_valid():
            form.save()
            return redirect('division_details')
    context={'form':form, 'participants':participants}
    return render(request,'projectTypes.html',context)

@login_required(login_url='login')
def charts(request):
    projects=Project.objects.all().values('project_status').annotate(total=Count('project_status')).order_by('-total')

    context={
        'projects':projects,
    }
    return render(request,'chart.html',context)



@login_required(login_url='login')
def milestone_list(request):
    milestones = Milestone.objects.select_related('project', 'stage').all().order_by('-due_date', '-id')
    manageable_milestone_ids = set()
    if request.user.role in PROJECT_WORKER_ROLES:
        manageable_milestone_ids = set(
            milestones.filter(project__in=assigned_projects(request.user)).values_list('id', flat=True)
        )

    # Search query
    query = request.GET.get('q', '').strip()
    if query:
        milestones = milestones.filter(
            Q(title__icontains=query) |
            Q(description__icontains=query) |
            Q(project__project_title__icontains=query) |
            Q(stage__name__icontains=query)
        )

    # Filter by project
    project_id = request.GET.get('project', '').strip()
    if project_id and project_id.isdigit():
        milestones = milestones.filter(project_id=int(project_id))

    # Filter by status
    status = request.GET.get('status', '').strip()
    if status:
        milestones = milestones.filter(status=status)

    # Filter by stage
    stage_id = request.GET.get('stage', '').strip()
    if stage_id and stage_id.isdigit():
        milestones = milestones.filter(stage_id=int(stage_id))

    # Key Performance Indicators (KPIs)
    all_milestones = Milestone.objects.all()
    total_milestones = all_milestones.count()
    completed_count = all_milestones.filter(status='completed').count()
    in_progress_count = all_milestones.filter(status='in_progress').count()
    pending_count = all_milestones.filter(status='pending').count()
    missed_count = all_milestones.filter(status='missed').count()

    today = date.today()
    overdue_count = all_milestones.filter(due_date__lt=today).exclude(status='completed').count()

    avg_progress_agg = all_milestones.aggregate(Avg('progress_percentage'))['progress_percentage__avg']
    avg_progress = round(avg_progress_agg, 1) if avg_progress_agg is not None else 0

    completion_rate = round((completed_count / total_milestones * 100), 1) if total_milestones > 0 else 0

    projects = Project.objects.all().order_by('project_title')
    stages = ProjectStage.objects.all().order_by('stage_name')

    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    context = {
        'milestones': milestones,
        'manageable_milestone_ids': manageable_milestone_ids,
        'can_manage_project_work': request.user.role in PROJECT_WORKER_ROLES,
        'participants': participants,
        'projects': projects,
        'stages': stages,
        'stats': {
            'total': total_milestones,
            'completed': completed_count,
            'in_progress': in_progress_count,
            'pending': pending_count,
            'missed': missed_count,
            'overdue': overdue_count,
            'avg_progress': avg_progress,
            'completion_rate': completion_rate,
        },
        'query': query,
        'selected_project': project_id,
        'selected_status': status,
        'selected_stage': stage_id,
    }
    return render(request, 'milestone_list.html', context)


@login_required(login_url='login')
def milestone_detail(request, pk):
    milestone = get_object_or_404(Milestone.objects.select_related('project', 'stage'), pk=pk)
    if not user_assigned_to_project(request.user, milestone.project):
        return HttpResponseForbidden("You are not assigned to this milestone's project.")
    sibling_milestones = Milestone.objects.filter(project=milestone.project).exclude(pk=milestone.pk)

    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    context = {
        'milestone': milestone,
        'project': milestone.project,
        'stage': milestone.stage,
        'sibling_milestones': sibling_milestones,
        'participants': participants,
        'can_manage_milestone': (
            project_worker_assigned_to_project(request.user, milestone.project)
        ),
        'can_update_milestone_progress': (
            project_worker_assigned_to_project(request.user, milestone.project)
        ),
    }
    return render(request, 'milestone_detail.html', context)


@login_required(login_url='login')
def milestone_create(request):
    if getattr(request.user, 'role', None) not in PROJECT_WORKER_ROLES:
        return HttpResponseForbidden("Only project delivery professionals can add project milestones.")

    initial = {}
    if request.GET.get('project'):
        initial['project'] = request.GET.get('project')

    if request.method == 'POST':
        form = MilestoneForm(request.POST)
        assigned_project_queryset = assigned_projects(request.user)
        form.fields['project'].queryset = assigned_project_queryset
        if form.is_valid():
            milestone_obj = form.save(commit=False)
            if not project_worker_assigned_to_project(request.user, milestone_obj.project):
                return HttpResponseForbidden("You can only add milestones to projects assigned to you.")
            milestone_obj.stage = ProjectStage.objects.filter(
                project=milestone_obj.project,
                stage_name__iexact=milestone_obj.stage_description.strip(),
            ).first() if milestone_obj.stage_description.strip() else None
            milestone_obj.status = 'pending'
            milestone_obj.progress_percentage = 0
            milestone_obj.completion_date = None
            milestone_obj.save()

            audit(request, 'created', milestone_obj, project=milestone_obj.project, changes={'title': milestone_obj.title})
            messages.success(request, f"Milestone '{milestone_obj.title}' created successfully!")
            return redirect('milestone_list')
    else:
        form = MilestoneForm(initial=initial)
        assigned_project_queryset = assigned_projects(request.user)
        form.fields['project'].queryset = assigned_project_queryset

    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    selected_project_id = request.POST.get('project') if request.method == 'POST' else initial.get('project')
    preselected_project = assigned_projects(request.user).filter(pk=selected_project_id).first() if selected_project_id else None
    return render(request, 'milestone_form.html', {
        'form': form,
        'title': 'Create New Milestone',
        'participants': participants,
        'preselected_project': preselected_project,
    })


@login_required(login_url='login')
def milestone_update(request, pk):
    milestone_obj = get_object_or_404(Milestone, pk=pk)
    if request.user.role not in PROJECT_WORKER_ROLES:
        return HttpResponseForbidden("Only project delivery professionals can edit milestones.")
    if not project_worker_assigned_to_project(request.user, milestone_obj.project):
        return HttpResponseForbidden("You can only edit milestones for projects assigned to you.")
    if request.method == 'POST':
        form = MilestoneForm(request.POST, instance=milestone_obj)
        form.fields['project'].queryset = assigned_projects(request.user)
        if form.is_valid():
            milestone_obj = form.save(commit=False)
            if not project_worker_assigned_to_project(request.user, milestone_obj.project):
                return HttpResponseForbidden("You can only edit milestones for projects assigned to you.")
            milestone_obj.stage = ProjectStage.objects.filter(
                project=milestone_obj.project,
                stage_name__iexact=milestone_obj.stage_description.strip(),
            ).first() if milestone_obj.stage_description.strip() else None
            if milestone_obj.progress_percentage == 100 and milestone_obj.status != 'completed':
                milestone_obj.status = 'completed'
                if not milestone_obj.completion_date:
                    milestone_obj.completion_date = date.today()
            milestone_obj.save()

            audit(request, 'updated', milestone_obj, project=milestone_obj.project, changes={'title': milestone_obj.title})
            messages.success(request, f"Milestone '{milestone_obj.title}' updated successfully!")
            return redirect('milestone_list')
    else:
        form = MilestoneForm(instance=milestone_obj)
        form.fields['project'].queryset = assigned_projects(request.user)

    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    return render(request, 'milestone_form.html', {'form': form, 'milestone': milestone_obj, 'title': 'Edit Milestone', 'participants': participants})


@login_required(login_url='login')
@require_POST
def milestone_quick_update(request, pk):
    milestone_obj = get_object_or_404(Milestone, pk=pk)
    if not project_worker_assigned_to_project(request.user, milestone_obj.project):
        return HttpResponseForbidden("Only an assigned project delivery professional can update milestone progress.")
    if milestone_obj.verification_status == 'pending':
        messages.error(request, 'This milestone is awaiting verification and cannot be changed.')
        return redirect('milestone_detail', pk=milestone_obj.pk)

    status = request.POST.get('status')
    progress = request.POST.get('progress_percentage')
    if status and status not in {choice[0] for choice in Milestone.STATUS_CHOICES}:
        messages.error(request, 'Choose a valid milestone status.')
        return redirect('milestone_detail', pk=milestone_obj.pk)
    if status == 'missed':
        return HttpResponseForbidden("Project delivery professionals cannot mark a milestone as missed.")
    if not status and (progress is None or progress == ''):
        messages.error(request, 'Provide a milestone status or completion percentage.')
        return redirect('milestone_detail', pk=milestone_obj.pk)
    if progress is not None and progress != '':
        try:
            progress_value = int(progress)
        except ValueError:
            messages.error(request, 'Progress must be a whole number from 0 to 100.')
            return redirect('milestone_detail', pk=milestone_obj.pk)
        if not 0 <= progress_value <= 100:
            messages.error(request, 'Progress must be between 0 and 100.')
            return redirect('milestone_detail', pk=milestone_obj.pk)
        milestone_obj.progress_percentage = progress_value
        if progress_value < 100 and milestone_obj.status == 'completed':
            milestone_obj.status = 'in_progress'
            milestone_obj.completion_date = None
    if status:
        milestone_obj.status = status
        if status == 'completed':
            milestone_obj.progress_percentage = 100
            milestone_obj.completion_date = milestone_obj.completion_date or date.today()
    if milestone_obj.verification_status == 'rejected':
        milestone_obj.verification_status = 'not_submitted'
        milestone_obj.verification_comments = ''
        milestone_obj.verified_by = None
        milestone_obj.verified_at = None
    milestone_obj.save()
    audit(request, 'quick_updated', milestone_obj, project=milestone_obj.project, changes={'status': milestone_obj.status, 'progress': milestone_obj.progress_percentage})
    messages.success(request, f"Milestone '{milestone_obj.title}' updated.")
    return redirect(request.META.get('HTTP_REFERER', 'milestone_list'))


@login_required(login_url='login')
@require_POST
def submit_milestone_verification(request, pk):
    milestone_obj = get_object_or_404(Milestone, pk=pk)
    if not project_worker_assigned_to_project(request.user, milestone_obj.project):
        return HttpResponseForbidden("Only an assigned project delivery professional can submit milestone verification.")
    if milestone_obj.progress_percentage < 100 or milestone_obj.status != 'completed':
        messages.error(request, 'Complete the milestone before submitting it for verification.')
        return redirect('milestone_detail', pk=milestone_obj.pk)
    if milestone_obj.verification_status == 'pending':
        messages.info(request, 'This milestone is already awaiting verification.')
        return redirect('milestone_detail', pk=milestone_obj.pk)
    if milestone_obj.verification_status == 'approved':
        messages.info(request, 'This milestone has already been verified.')
        return redirect('milestone_detail', pk=milestone_obj.pk)

    milestone_obj.verification_status = 'pending'
    milestone_obj.verification_comments = ''
    milestone_obj.verified_by = None
    milestone_obj.verified_at = None
    milestone_obj.save(update_fields=[
        'verification_status', 'verification_comments', 'verified_by', 'verified_at',
    ])
    audit(request, 'milestone_submitted_for_verification', milestone_obj, project=milestone_obj.project)
    messages.success(request, f"Milestone '{milestone_obj.title}' submitted for verification.")
    return redirect('milestone_detail', pk=milestone_obj.pk)


@login_required(login_url='login')
def milestone_delete(request, pk):
    milestone_obj = get_object_or_404(Milestone, pk=pk)
    if request.user.role not in PROJECT_WORKER_ROLES:
        return HttpResponseForbidden("Only project delivery professionals can delete milestones.")
    if not project_worker_assigned_to_project(request.user, milestone_obj.project):
        return HttpResponseForbidden("You can only delete milestones for projects assigned to you.")
    if request.method == 'POST':
        title = milestone_obj.title
        audit(request, 'deleted', milestone_obj, project=milestone_obj.project, changes={'title': title})
        milestone_obj.delete()
        messages.success(request, f"Milestone '{title}' deleted.")
        return redirect('milestone_list')

    return _render_delete_confirmation(
        request,
        'milestone_confirm_delete.html',
        title='Delete this milestone?',
        kind='Milestone',
        name=milestone_obj.title,
        return_url=reverse('milestone_detail', args=[milestone_obj.pk]),
        details=[
            ('Project', milestone_obj.project.project_title),
            ('Status', milestone_obj.get_status_display()),
        ],
        warning='This milestone and its recorded progress will be permanently removed from the project.',
    )



@login_required(login_url='login')
def notification_list(request):
    notifications = Notification.objects.filter(user=request.user).order_by('-is_read', '-created_at')
    return render(request, 'notification_list.html', {'notifications': notifications})

@login_required(login_url='login')
def notification_create(request):
    form=NotificationForm()
    if request.method=='POST':
        form=NotificationForm(request.POST,request.FILES)
        if form.is_valid():
            form.save()
            return redirect('notification_list')

    return render(request, 'notification_create.html',{'form':form})


@login_required(login_url='login')
@require_GET
def api_unread_notifications(request):
    qs = Notification.objects.filter(user=request.user)
    unread_count = qs.filter(is_read=False).count()
    recent = list(qs.order_by('-created_at')[:10])

    data = []
    for n in recent:
        data.append({
            'id': n.id,
            'title': n.title or 'Notification',
            'message': n.message or '',
            'notification_type': n.notification_type or 'system',
            'link': n.link or '/notifications/',
            'is_read': n.is_read,
            'created_at': n.created_at.strftime('%Y-%m-%d %H:%M') if n.created_at else '',
            'timesince': f"{timesince(n.created_at)} ago" if n.created_at else 'just now',
        })

    latest_id = data[0]['id'] if data else 0
    return JsonResponse({
        'status': 'success',
        'unread_count': unread_count,
        'notifications': data,
        'latest_id': latest_id,
    })


@login_required(login_url='login')
def api_mark_notification_read(request, pk):
    try:
        notification = Notification.objects.get(id=pk, user=request.user)
        if not notification.is_read:
            notification.is_read = True
            notification.save(update_fields=['is_read'])
        return JsonResponse({'status': 'success', 'id': pk})
    except Notification.DoesNotExist:
        return JsonResponse({'status': 'error', 'message': 'Notification not found'}, status=404)


@login_required(login_url='login')
def api_mark_all_read(request):
    Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
    return JsonResponse({'status': 'success'})


@login_required(login_url='login')
def media_list(request):
    if request.method == 'POST':
        form = MediaForm(request.POST, request.FILES)
        if form.is_valid():
            media_item = form.save(commit=False)
            if request.user.is_authenticated:
                media_item.uploaded_by = request.user
            media_item.save()
            messages.success(request, 'Media asset uploaded successfully.')
            return redirect('media_list')
    else:
        form = MediaForm()

    media_files = Media.objects.select_related('project', 'uploaded_by').all().order_by('-uploaded_at', '-id')

    project_id = request.GET.get('project')
    media_type = request.GET.get('type')
    search_query = request.GET.get('q')

    if project_id:
        media_files = media_files.filter(project_id=project_id)
    if media_type and media_type != 'all':
        media_files = media_files.filter(media_type__iexact=media_type)
    if search_query:
        media_files = media_files.filter(
            Q(caption__icontains=search_query) |
            Q(file__icontains=search_query) |
            Q(project__project_title__icontains=search_query)
        )

    projects = Project.objects.all().order_by('project_title')

    all_media = Media.objects.all()
    total_media = all_media.count()
    total_images = all_media.filter(media_type__iexact='image').count()
    total_videos = all_media.filter(media_type__iexact='video').count()
    total_docs = all_media.filter(Q(media_type__iexact='pdf') | Q(media_type__iexact='document')).count()
    projects_count = all_media.exclude(project__isnull=True).values('project').distinct().count()

    context = {
        "media_files": media_files,
        "form": form,
        "projects": projects,
        "total_media": total_media,
        "total_images": total_images,
        "total_videos": total_videos,
        "total_docs": total_docs,
        "projects_count": projects_count,
        "selected_project": int(project_id) if project_id and project_id.isdigit() else None,
        "selected_type": media_type or 'all',
        "search_query": search_query or '',
    }

    return render(request, "media_list.html", context)

@login_required(login_url='login')
def media_upload(request):
    form = MediaForm()
    if request.method == 'POST':
        form = MediaForm(request.POST, request.FILES)
        if form.is_valid():
            form.save()
            return redirect('media_list')

    return render(request, 'media_upload.html', {'form': form})


@login_required(login_url='login')
def delete_media(request, id):
    media = get_object_or_404(Media, id=id)
    if not (request.user.is_superuser or media.uploaded_by_id == request.user.id):
        return HttpResponseForbidden("You do not have permission to delete this media asset.")
    if request.method == 'POST':
        media.delete()
        messages.success(request, 'Media asset deleted successfully.')
        return redirect('media_list')
    return _render_delete_confirmation(
        request,
        'media_delete_confirm.html',
        title='Delete this media asset?',
        kind='Media asset',
        name=media.caption or media.file.name.rsplit('/', 1)[-1],
        return_url=reverse('media_list'),
        details=[
            ('Media type', media.get_media_type_display()),
            ('Related project', media.project.project_title if media.project_id else None),
            ('Uploaded', media.uploaded_at.strftime('%B %d, %Y') if media.uploaded_at else None),
        ],
        warning='This uploaded file will be permanently removed from the media library.',
    )

@login_required(login_url='login')
def milestone(request):
    milestones=Milestone.objects.all()
    return render(request,'milestone.html',{'milestones':milestones})




# 🔹 Project Detail View
@login_required(login_url='login')
def project_detail(request, pk):
    project = get_object_or_404(
        Project.objects.select_related('category', 'district', 'project_division', 'created_by'),
        id=pk
    )
    comments = project.comments.select_related('user').order_by('-created_at')
    stages = project.stages.prefetch_related('milestones').all()
    milestones = project.milestones.all()
    expenses = project.expenses.all()
    media = project.media.all()
    image_media = media.filter(media_type='image')
    documents = project.documents.all()
    progress_reports = project.progress_reports.all()
    risks = project.risks.all()
    issues = project.issues.prefetch_related('evidence_files__uploaded_by').all()
    tenders = project.tenders.all()

    # Documents split into image files (previewable) and file attachments
    import os
    IMAGE_EXTS = ('.jpg', '.jpeg', '.png', '.gif', '.webp')
    image_documents, file_documents = [], []
    for doc in documents:
        ext = os.path.splitext(doc.file.name or '')[1].lower()
        (image_documents if ext in IMAGE_EXTS else file_documents).append(doc)

    # Calculate financial metrics
    b_total = float(project.project_Budgeting or 0)
    s_total = float(project.amount_spent or 0)
    remaining = max(0.0, b_total - s_total)
    utilization = round((s_total / b_total * 100), 1) if b_total > 0 else 0.0
    stage_progress = project.stages.aggregate(v=Avg('progress_percentage'))['v']
    latest_progress = project.progress_updates.order_by('-date_reported').first()
    live_progress = (
        latest_progress.progress_percentage
        if latest_progress else round(stage_progress or 0)
    )

    is_officer = request.user.is_superuser or (getattr(request.user, 'role', None) in OFFICER_ROLES)
    can_manage_project_stages = (
        project_worker_assigned_to_project(request.user, project)
    )
    is_responsible = is_officer or user_assigned_to_project(request.user, project)

    if request.method == "POST":
        action = request.POST.get('action', 'comment')

        if action in {
            'stage_add', 'stage_quick', 'job_progress_update',
            'milestone_add', 'milestone_quick', 'milestone_edit', 'expense_add',
        } and not can_manage_project_stages:
            return HttpResponseForbidden(
                "Only an assigned project delivery professional can manage this project's work records."
            )

        if action == 'job_progress_update':
            stage = get_object_or_404(ProjectStage, pk=request.POST.get('stage_id'), project=project)
            try:
                progress = int(request.POST.get('progress_percentage', ''))
            except (TypeError, ValueError):
                messages.error(request, "Enter a whole-number progress value from 0 to 100.")
                return redirect('project_details', pk=project.id)
            if not 0 <= progress <= 100:
                messages.error(request, "Progress must be between 0 and 100.")
                return redirect('project_details', pk=project.id)

            stage.progress_percentage = progress
            if progress == 100:
                stage.status = 'completed'
                stage.completed_on = stage.completed_on or timezone.localdate()
            elif stage.status == 'completed':
                stage.status = 'in_progress' if progress else 'not_started'
                stage.completed_on = None
            elif progress > 0 and stage.status == 'not_started':
                stage.status = 'in_progress'
            try:
                stage.full_clean()
                update = ProgressUpdate(
                    project=project,
                    stage=stage,
                    reported_by=request.user,
                    description=request.POST.get('description', '').strip()
                    or f"Stage progress updated to {progress}%.",
                    progress_percentage=progress,
                )
                update.full_clean()
            except ValidationError as exc:
                messages.error(request, f"Could not update progress: {exc}")
                return redirect('project_details', pk=project.id)

            with transaction.atomic():
                stage.save()
                update.save()
            audit(
                request,
                'stage_progress_updated',
                stage,
                project=project,
                changes={'progress_percentage': progress},
            )
            messages.success(request, f"{stage.stage_name} progress updated to {progress}%.")
            return redirect('project_details', pk=project.id)

        if action == 'stage_add' and can_manage_project_stages:
            # Contractors enter the project stages manually; nothing is auto-created.
            form = ProjectStageInlineForm(request.POST)
            if form.is_valid():
                stage = form.save(commit=False)
                stage.project = project
                if stage.order in (None, 0) and not stage.pk:
                    stage.order = (project.stages.aggregate(m=Max('order'))['m'] or 0) + 1
                stage.save()
                refresh_project_status(project, actor=request.user)
                audit(request, 'created', stage, project=project, changes={'stage_name': stage.stage_name})
                messages.success(request, f"Stage '{stage.stage_name}' added to the project roadmap.")
                return redirect('project_details', pk=project.id)
            messages.error(request, "Could not add stage — check the form fields.")

        elif action == 'stage_quick' and can_manage_project_stages:
            stage = get_object_or_404(ProjectStage, pk=request.POST.get('stage_id'), project=project)
            status = request.POST.get('status')
            if status in [choice[0] for choice in ProjectStage.STATUS_CHOICES]:
                stage.status = status
                if status == 'completed':
                    stage.progress_percentage = 100
                    stage.completed_on = timezone.localdate()
                elif status == 'not_started':
                    stage.progress_percentage = 0
                    stage.completed_on = None
                stage.save()
                refresh_project_status(project, actor=request.user)
                audit(request, 'stage_status_changed', stage, project=project, changes={'status': status})
                messages.success(request, f"{stage.stage_name} marked {stage.get_status_display()}.")
            return redirect('project_details', pk=project.id)

        elif action == 'milestone_add' and can_manage_project_stages:
            form = MilestoneInlineForm(request.POST, project=project)
            if form.is_valid():
                ms = form.save(commit=False)
                ms.project = project
                if ms.progress_percentage >= 100 and ms.status != 'completed':
                    ms.status = 'completed'
                if ms.status == 'completed' and not ms.completion_date:
                    ms.completion_date = timezone.localdate()
                ms.save()
                # Attach any evidence files uploaded with the milestone
                # (images, videos, PDFs, documents — multiple allowed).
                evidence_files = request.FILES.getlist('evidence_files')
                for f in evidence_files:
                    MilestoneStageEvidence.objects.create(
                        milestone=ms,
                        stage=ms.stage,
                        project=project,
                        uploaded_by=request.user,
                        file=f,
                    )
                _sync_stage_after_milestone(ms)
                refresh_project_status(project, actor=request.user)
                audit(request, 'created', ms, project=project, changes={'title': ms.title})
                msg = f"Milestone '{ms.title}' added."
                if evidence_files:
                    msg += f" {len(evidence_files)} evidence file(s) attached."
                messages.success(request, msg)
                return redirect('project_details', pk=project.id)
            messages.error(request, "Could not add milestone — check the form fields.")

        elif action == 'milestone_quick' and can_manage_project_stages:
            ms = get_object_or_404(Milestone, pk=request.POST.get('milestone_id'), project=project)
            status = request.POST.get('status')
            progress = request.POST.get('progress_percentage')
            if status in [c[0] for c in Milestone.STATUS_CHOICES]:
                ms.status = status
                if status == 'completed':
                    ms.progress_percentage = 100
                    if not ms.completion_date:
                        ms.completion_date = timezone.localdate()
            if progress not in (None, ''):
                try:
                    p_val = int(progress)
                    if 0 <= p_val <= 100:
                        ms.progress_percentage = p_val
                        if p_val == 100:
                            ms.status = 'completed'
                            if not ms.completion_date:
                                ms.completion_date = timezone.localdate()
                except ValueError:
                    pass
            # Keep status, progress and completion date consistent before saving.
            ms.sync_completion()
            ms.save()
            _sync_stage_after_milestone(ms)
            refresh_project_status(project, actor=request.user)
            audit(request, 'quick_updated', ms, project=project, changes={'status': ms.status, 'progress': ms.progress_percentage})
            messages.success(request, f"Milestone '{ms.title}' updated.")
            return redirect('project_details', pk=project.id)

        elif action == 'milestone_edit' and can_manage_project_stages:
            ms = get_object_or_404(Milestone, pk=request.POST.get('milestone_id'), project=project)
            form = MilestoneInlineForm(request.POST, instance=ms, project=project)
            if form.is_valid():
                saved = form.save(commit=False)
                if saved.progress_percentage >= 100 and saved.status != 'completed':
                    saved.status = 'completed'
                if saved.status == 'completed' and not saved.completion_date:
                    saved.completion_date = timezone.localdate()
                elif saved.status != 'completed':
                    saved.completion_date = None
                saved.save()
                _sync_stage_after_milestone(saved)
                refresh_project_status(project, actor=request.user)
                audit(request, 'updated', saved, project=project, changes={'title': saved.title, 'status': saved.status})
                messages.success(request, f"Milestone '{saved.title}' updated.")
                return redirect('project_details', pk=project.id)
            messages.error(request, "Could not update milestone — check the form fields.")

        elif action == 'expense_add' and can_manage_project_stages:
            form = ExpenseInlineForm(request.POST, request.FILES)
            if form.is_valid():
                expense = form.save(commit=False)
                expense.project = project
                expense.recorded_by = request.user
                expense.save()

                # Keep the project-level spend figures in sync.
                project.amount_spent = (project.amount_spent or Decimal('0.00')) + (expense.amount or Decimal('0.00'))
                project.save(update_fields=['amount_spent'])
                budget = Budget.objects.filter(project=project).first()
                if budget:
                    budget.spent_amount = (budget.spent_amount or Decimal('0.00')) + (expense.amount or Decimal('0.00'))
                    budget.save()
                else:
                    Budget.objects.create(
                        project=project,
                        allocated_amount=project.project_Budgeting or Decimal('0.00'),
                        spent_amount=expense.amount or Decimal('0.00'),
                    )

                audit(request, 'created', expense, project=project, changes={'title': expense.title, 'amount': str(expense.amount)})
                messages.success(request, f"Expense '{expense.title}' recorded.")
                return redirect('project_details', pk=project.id)
            messages.error(request, "Could not record expense — check the form fields.")

        elif action == 'expense_edit' and is_officer:
            exp = get_object_or_404(ProjectExpense, pk=request.POST.get('expense_id'), project=project)
            old_amount = exp.amount or Decimal('0.00')
            form = ExpenseInlineForm(request.POST, request.FILES, instance=exp)
            if form.is_valid():
                saved = form.save()
                # Re-sync the project-level spend figures with the corrected amount.
                diff = (saved.amount or Decimal('0.00')) - old_amount
                if diff:
                    project.amount_spent = (project.amount_spent or Decimal('0.00')) + diff
                    project.save(update_fields=['amount_spent'])
                    budget = Budget.objects.filter(project=project).first()
                    if budget:
                        budget.spent_amount = (budget.spent_amount or Decimal('0.00')) + diff
                        budget.save()
                audit(request, 'updated', saved, project=project, changes={'title': saved.title, 'amount': str(saved.amount)})
                messages.success(request, f"Expense '{saved.title}' updated.")
                return redirect('project_details', pk=project.id)
            messages.error(request, "Could not update expense — check the form fields.")

        elif action == 'issue_add':
            form = IssueInlineForm(request.POST, request.FILES)
            if form.is_valid():
                issue = form.save(commit=False)
                issue.project = project
                issue.user = request.user
                try:
                    issue.response_due_at = _issue_response_deadline(issue.severity)
                except IssueResponsePolicy.DoesNotExist:
                    form.add_error(None, 'No response-time target is configured for this issue severity.')
                else:
                    issue.save()

                    # Save multiple evidence files (images, videos, documents)
                    evidence_files = request.FILES.getlist('evidence_files')
                    allowed_extensions = {
                        '.pdf', '.jpg', '.jpeg', '.png', '.gif', '.webp', '.mp4',
                        '.mov', '.avi', '.mkv', '.webm', '.doc', '.docx', '.xls', '.xlsx',
                        '.txt', '.csv',
                    }
                    evidence_saved = 0
                    for upload in evidence_files:
                        extension = '.' + upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
                        if extension not in allowed_extensions:
                            messages.error(request, f"Unsupported evidence type: {upload.name}")
                            continue
                        if upload.size > 20 * 1024 * 1024:
                            messages.error(request, f"Evidence {upload.name} exceeds the 20 MB limit.")
                            continue
                        IssueEvidence.objects.create(
                            issue=issue,
                            uploaded_by=request.user,
                            file=upload,
                        )
                        evidence_saved += 1

                    audit(request, 'issue_reported', issue, project=project)
                    if project.created_by:
                        notify(project.created_by, 'issue', 'New project issue', issue.title, f'/issues/{issue.id}/')
                    msg = "Issue reported successfully."
                    if evidence_saved:
                        msg += f" {evidence_saved} evidence file(s) attached."
                    messages.success(request, msg)
                    return redirect('project_details', pk=project.id)
            messages.error(request, "Could not report issue — check the form fields.")

        elif action == 'issue_edit' and is_officer:
            iss = get_object_or_404(ReportIssue, pk=request.POST.get('issue_id'), project=project)
            form = IssueInlineForm(request.POST, request.FILES, instance=iss)
            if form.is_valid():
                updated_issue = form.save(commit=False)
                if updated_issue.severity != iss.severity:
                    try:
                        updated_issue.response_due_at = _issue_response_deadline(updated_issue.severity)
                    except IssueResponsePolicy.DoesNotExist:
                        form.add_error(None, 'No response-time target is configured for this issue severity.')
                if not form.errors:
                    updated_issue.save()
                    audit(request, 'issue_updated', updated_issue, project=project,
                          changes={'title': updated_issue.title, 'status': updated_issue.status})
                    if updated_issue.user and updated_issue.user != request.user:
                        notify(updated_issue.user, 'issue', 'Issue updated',
                               f"'{updated_issue.title}' was updated by an officer.",
                               f'/issues/{updated_issue.id}/')
                    messages.success(request, f"Issue '{updated_issue.title}' updated.")
                    return redirect('project_details', pk=project.id)
            messages.error(request, "Could not update issue — check the form fields.")

        elif action == 'issue_status' and is_officer:
            iss = get_object_or_404(ReportIssue, pk=request.POST.get('issue_id'), project=project)
            new_status = request.POST.get('status')
            if new_status in [c[0] for c in ReportIssue.STATUS_CHOICES]:
                notes = request.POST.get('resolution_notes', '').strip()
                closing = new_status in {'resolved', 'dismissed'}
                if closing and not notes:
                    messages.error(request, 'Add a resolution note before closing this issue.')
                else:
                    iss.status = new_status
                    iss.resolved = closing
                    iss.closed_at = timezone.now() if closing else None
                    iss.resolved_by = request.user if closing else None
                    if notes:
                        iss.resolution_notes = notes
                    iss.save()
                    if notes:
                        IssueResponse.objects.create(
                            issue=iss,
                            author=request.user,
                            response=notes,
                            is_internal=False,
                        )
                    audit(request, 'issue_status_changed', iss, project=project,
                          changes={'status': new_status})
                    if iss.user:
                        notify(iss.user, 'issue', 'Issue status updated',
                               f"'{iss.title}' is now {iss.get_status_display()}.",
                               f'/issues/{iss.id}/')
                    messages.success(request, f"Issue '{iss.title}' marked {iss.get_status_display()}.")
            return redirect('project_details', pk=project.id)

        else:  # comment
            form = CommentForm(request.POST)
            if form.is_valid():
                comment = form.save(commit=False)
                comment.project = project
                comment.user = request.user
                comment.save()
                return redirect('project_details', pk=project.id)
    else:
        form = CommentForm()

    context = {
        'project': project,
        'comments': comments,
        'stages': stages,
        'milestones': milestones,
        'expenses': expenses,
        'media': media,
        'image_media': image_media,
        'documents': documents,
        'progress_reports': progress_reports,
        'risks': risks,
        'issues': issues,
        'tenders': tenders,
        # Contractor visibility for end users: every contractor linked to the
        # project, plus their stage reports as the works record.
        'project_contractors': project.contractors.all().prefetch_related('documents'),
        'contractor_stage_reports': StageReport.objects.filter(
            project=project
        ).select_related('stage', 'reported_by').prefetch_related('images').order_by('-created_at'),
        'image_documents': image_documents,
        'file_documents': file_documents,
        'b_total': b_total,
        's_total': s_total,
        'remaining': remaining,
        'utilization': utilization,
        'live_progress': live_progress,
        'form': form,
        'is_officer': is_officer,
        'can_manage_project_stages': can_manage_project_stages,
        'is_assigned_contractor': (
            getattr(request.user, 'role', None) == 'contractor'
            and contractor_assigned_to_project(request.user, project)
        ),
        'milestone_form': MilestoneInlineForm(project=project),
        'stage_form': ProjectStageInlineForm(),
        'project_statuses': Project.STATUS_CHOICES,
        'expense_form': ExpenseInlineForm(),
        'issue_form': IssueInlineForm(),
    }
    return render(request, 'project_detail.html', context)

@login_required(login_url='login')
def contractor_project_works(request, pk):
    """Detailed view of one project the logged-in contractor is working on:
    their assigned stages, submitted works reports with photo evidence, and
    everything else about the project they are associated with."""
    project = get_object_or_404(Project, id=pk)

    # Access check: the user must be associated with the project (contractor
    # role with activity on it, participation, a past report, or being a gov officer).
    projects_for_user, _detected = _detect_projects_for_user(request.user)
    is_associated = projects_for_user.filter(id=project.id).exists()
    is_gov = request.user.is_superuser or (getattr(request.user, 'role', None) in OFFICER_ROLES)
    if not (is_associated or is_gov):
        messages.error(request, 'You are not associated with this project.')
        return redirect('contractor_performance')

    if request.method == 'POST' and request.POST.get('action') == 'expense_add':
        if not project_worker_assigned_to_project(request.user, project):
            return HttpResponseForbidden("Only the assigned project contractor can report project expenditure.")
        expense_form = ExpenseInlineForm(request.POST, request.FILES)
        if expense_form.is_valid():
            expense = expense_form.save(commit=False)
            expense.project = project
            expense.recorded_by = request.user
            with transaction.atomic():
                expense.save()
                project.amount_spent = (project.amount_spent or Decimal('0.00')) + (expense.amount or Decimal('0.00'))
                project.save(update_fields=['amount_spent'])
                budget = Budget.objects.filter(project=project).first()
                if budget:
                    budget.spent_amount = (budget.spent_amount or Decimal('0.00')) + (expense.amount or Decimal('0.00'))
                    budget.save(update_fields=['spent_amount', 'last_updated'])
                else:
                    Budget.objects.create(
                        project=project,
                        allocated_amount=project.project_Budgeting or Decimal('0.00'),
                        spent_amount=expense.amount or Decimal('0.00'),
                    )
            audit(request, 'created', expense, project=project, changes={
                'title': expense.title,
                'amount': str(expense.amount),
                'reported_by': request.user.get_full_name() or request.user.username,
            })
            messages.success(request, f"Expense '{expense.title}' recorded in the project budget history.")
            return redirect(f"{reverse('contractor_project_works', args=[project.pk])}?tab=finance")
        messages.error(request, "Could not record the expense. Check the required fields and try again.")
        return redirect(f"{reverse('contractor_project_works', args=[project.pk])}?tab=finance")

    if request.method == 'POST' and request.POST.get('action') in {
        'report_update', 'report_delete',
    }:
        if request.user.role not in PROJECT_WORKER_ROLES:
            return HttpResponseForbidden("Only project delivery professionals can edit or delete their progress reports.")

        report = get_object_or_404(
            StageReport,
            pk=request.POST.get('report_id'),
            project=project,
            reported_by=request.user,
        )
        reports_url = f"{reverse('contractor_project_works', args=[project.pk])}?tab=reports"

        if request.POST.get('action') == 'report_delete':
            files_to_delete = []
            for field_file in (report.photo, report.supporting_document):
                if field_file:
                    files_to_delete.append((field_file.storage, field_file.name))
            for evidence in report.images.all():
                if evidence.image:
                    files_to_delete.append((evidence.image.storage, evidence.image.name))
            for evidence in report.attachments.all():
                if evidence.file:
                    files_to_delete.append((evidence.file.storage, evidence.file.name))
            with transaction.atomic():
                audit(
                    request,
                    'stage_report_deleted',
                    report,
                    project=project,
                    changes={
                        'stage': report.stage_description,
                        'submitted_at': report.created_at.isoformat(),
                        'evidence_files': [name for _storage, name in files_to_delete],
                    },
                )
                report.delete()
                transaction.on_commit(
                    lambda queued_files=files_to_delete: [
                        storage.delete(name) for storage, name in queued_files
                    ]
                )
            messages.success(request, 'Your progress report and its evidence were deleted.')
            return redirect(reports_url)

        try:
            uploads = (
                list(request.FILES.getlist('photos'))
                + list(request.FILES.getlist('attachments'))
            )
            if request.FILES.get('photo'):
                uploads.append(request.FILES['photo'])
            if request.FILES.get('supporting_document'):
                uploads.append(request.FILES['supporting_document'])

            allowed_extensions = {
                '.pdf', '.jpg', '.jpeg', '.png', '.gif', '.webp', '.mp4',
                '.mov', '.avi', '.mkv', '.webm', '.doc', '.docx', '.xls', '.xlsx',
            }
            image_field = StageReportImage._meta.get_field('image')
            for upload in uploads:
                extension = '.' + upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
                if extension not in allowed_extensions:
                    raise ValidationError(f"Unsupported attachment type: {upload.name}")
                if upload.size > 20 * 1024 * 1024:
                    raise ValidationError(f"Attachment {upload.name} exceeds the 20 MB limit.")
                if extension in {'.jpg', '.jpeg', '.png', '.gif', '.webp'}:
                    image_field.clean(upload, None)

            previous_values = {
                'stage_description': report.stage_description,
                'description': report.description,
                'location': report.location,
                'progress_percentage': report.progress_percentage,
                'delay_reason': report.delay_reason,
                'corrective_actions': report.corrective_actions,
            }
            stage_description = (
                request.POST.get('stage_description', '').strip()
            )
            report.stage_description = stage_description
            report.stage = ProjectStage.objects.filter(
                project=project,
                stage_name__iexact=stage_description,
            ).first() if stage_description else None
            report.description = request.POST.get('description', '').strip()
            report.location = request.POST.get('location', '').strip()
            report.progress_percentage = request.POST.get('progress_percentage', '')
            report.delay_reason = request.POST.get('delay_reason', '').strip()
            report.corrective_actions = request.POST.get('corrective_actions', '').strip()

            files_to_delete = []
            if request.FILES.get('photo'):
                if report.photo:
                    files_to_delete.append((report.photo.storage, report.photo.name))
                report.photo = request.FILES['photo']
            elif request.POST.get('remove_photo') == 'on' and report.photo:
                files_to_delete.append((report.photo.storage, report.photo.name))
                report.photo = None

            if request.FILES.get('supporting_document'):
                if report.supporting_document:
                    files_to_delete.append((
                        report.supporting_document.storage,
                        report.supporting_document.name,
                    ))
                report.supporting_document = request.FILES['supporting_document']
            elif request.POST.get('remove_supporting_document') == 'on' and report.supporting_document:
                files_to_delete.append((
                    report.supporting_document.storage,
                    report.supporting_document.name,
                ))
                report.supporting_document = None

            # Any change to a reviewed submission must be checked again.
            report.review_status = 'pending'
            report.reviewer_comments = ''
            report.reviewed_by = None
            report.reviewed_at = None
            report.full_clean()

            with transaction.atomic():
                report.save()
                image_ids_to_remove = request.POST.getlist('remove_image_ids')
                for evidence in report.images.filter(pk__in=image_ids_to_remove):
                    if evidence.image:
                        files_to_delete.append((evidence.image.storage, evidence.image.name))
                    evidence.delete()

                attachment_ids_to_remove = request.POST.getlist('remove_attachment_ids')
                for evidence in report.attachments.filter(pk__in=attachment_ids_to_remove):
                    if evidence.file:
                        files_to_delete.append((evidence.file.storage, evidence.file.name))
                    evidence.delete()

                for image_file in request.FILES.getlist('photos'):
                    StageReportImage.objects.create(report=report, image=image_file)
                for attachment_file in request.FILES.getlist('attachments'):
                    StageReportAttachment.objects.create(report=report, file=attachment_file)

                if report.stage:
                    report.stage.progress_percentage = report.progress_percentage
                    report.stage.save(update_fields=['progress_percentage'])

                audit(
                    request,
                    'stage_report_updated',
                    report,
                    project=project,
                    changes={
                        'before': previous_values,
                        'after': {
                            **previous_values,
                            'stage_description': report.stage_description,
                            'description': report.description,
                            'location': report.location,
                            'progress_percentage': report.progress_percentage,
                            'delay_reason': report.delay_reason,
                            'corrective_actions': report.corrective_actions,
                        },
                        'review_status': 'pending',
                    },
                )
                transaction.on_commit(
                    lambda queued_files=files_to_delete: [
                        storage.delete(name) for storage, name in queued_files
                    ]
                )

            messages.success(
                request,
                'Your progress report was updated and returned to the review queue.',
            )
        except (ValueError, ValidationError) as error:
            messages.error(request, f'Unable to update report: {error}')
        return redirect(reports_url)

    if request.method == 'POST' and request.POST.get('action') == 'issue_add':
        form = IssueInlineForm(request.POST)
        if form.is_valid():
            issue = form.save(commit=False)
            issue.project = project
            issue.user = request.user
            try:
                issue.response_due_at = _issue_response_deadline(issue.severity)
            except IssueResponsePolicy.DoesNotExist:
                form.add_error(None, 'No response-time target is configured for this issue severity.')
            else:
                issue.save()

                # Save multiple evidence files (images, videos, documents)
                evidence_files = request.FILES.getlist('evidence_files')
                allowed_extensions = {
                    '.pdf', '.jpg', '.jpeg', '.png', '.gif', '.webp', '.mp4',
                    '.mov', '.avi', '.mkv', '.webm', '.doc', '.docx', '.xls', '.xlsx',
                    '.txt', '.csv',
                }
                evidence_saved = 0
                for upload in evidence_files:
                    extension = '.' + upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
                    if extension not in allowed_extensions:
                        messages.error(request, f"Unsupported evidence type: {upload.name}")
                        continue
                    if upload.size > 20 * 1024 * 1024:
                        messages.error(request, f"Evidence {upload.name} exceeds the 20 MB limit.")
                        continue
                    IssueEvidence.objects.create(
                        issue=issue,
                        uploaded_by=request.user,
                        file=upload,
                    )
                    evidence_saved += 1

                audit(request, 'issue_reported', issue, project=project)
                if project.created_by:
                    notify(project.created_by, 'issue', 'New project issue', issue.title, f'/issues/{issue.id}/')
                msg = "Issue reported successfully."
                if evidence_saved:
                    msg += f" {evidence_saved} evidence file(s) attached."
                messages.success(request, msg)
                return redirect(f"{reverse('contractor_project_works', args=[project.pk])}?tab=overview")
        messages.error(request, "Could not report issue — check the form fields.")
        return redirect(f"{reverse('contractor_project_works', args=[project.pk])}?tab=overview")

    # The contractor's own work record on this project
    my_reports = StageReport.objects.filter(
        project=project, reported_by=request.user
    ).select_related('stage').prefetch_related(
        'images', 'attachments'
    ).order_by('-created_at')

    # Everything the project team (any contractor) has reported
    all_reports = StageReport.objects.filter(
        project=project
    ).select_related('stage', 'reported_by').prefetch_related(
        'images', 'attachments'
    ).order_by('-created_at')

    stages = project.stages.prefetch_related('milestones').all()
    milestones = project.milestones.all()
    issues = project.issues.prefetch_related('evidence_files__uploaded_by').all()
    media = project.media.all()
    image_media = media.filter(media_type='image')
    documents = project.documents.all()
    progress_reports = project.progress_reports.all()
    expenses = project.expenses.select_related('recorded_by').order_by('-date', '-id')

    user_contractors = _contractors_for_user(request.user)
    awarded_tenders = project.tenders.filter(
        status='awarded',
        awarded_to__in=user_contractors,
    ).select_related('awarded_to').order_by('-award_date', '-created_at')
    is_officer = request.user.is_superuser or request.user.role in OFFICER_ROLES
    can_view_contract_documents = (
        is_officer
        or contractor_assigned_to_project(request.user, project)
        or awarded_tenders.exists()
    )
    if not can_view_contract_documents:
        documents = documents.exclude(category='contract')
    contract_value = sum(
        (tender.award_amount or Decimal('0.00') for tender in awarded_tenders),
        Decimal('0.00'),
    )
    if not contract_value:
        contract_value = project.project_Budgeting or Decimal('0.00')
    contract_value_label = (
        'Awarded contract value'
        if awarded_tenders and any(tender.award_amount for tender in awarded_tenders)
        else 'Project budget'
    )

    payment_requests = project.contractor_payment_requests.select_related(
        'contractor', 'submitted_by'
    )
    if request.user.role in PROJECT_WORKER_ROLES:
        payment_requests = payment_requests.filter(
            Q(submitted_by=request.user) | Q(contractor__in=user_contractors)
        )
    payment_requests = list(payment_requests.order_by('-created_at'))
    invoices_submitted = sum((payment.amount for payment in payment_requests), Decimal('0.00'))
    payments_approved = sum(
        (payment.amount for payment in payment_requests if payment.status in {'approved', 'paid'}),
        Decimal('0.00'),
    )
    payments_received = sum(
        (payment.amount for payment in payment_requests if payment.status == 'paid'),
        Decimal('0.00'),
    )

    b_total = float(project.project_Budgeting or 0)
    s_total = float(project.amount_spent or 0)
    budget_utilization = round((s_total / b_total) * 100, 1) if b_total > 0 else 0

    latest_my_report = my_reports.first()
    my_progress = (
        latest_my_report.progress_percentage
        if latest_my_report
        else round(sum(float(stage.progress_percentage or 0) for stage in stages) / len(stages))
        if stages
        else 0
    )
    inspections = milestones.filter(
        Q(title__icontains='inspection') | Q(title__icontains='handover')
    )

    context = {
        'project': project,
        'my_reports': my_reports,
        'all_reports': all_reports,
        'stages': stages,
        'milestones': milestones,
        'issues': issues,
        'image_media': image_media,
        'documents': documents,
        'progress_reports': progress_reports,
        'awarded_tenders': awarded_tenders,
        'contract_value': contract_value,
        'contract_value_label': contract_value_label,
        'payment_requests': payment_requests,
        'invoices_submitted': invoices_submitted,
        'payments_approved': payments_approved,
        'payments_received': payments_received,
        'inspections': inspections,
        'expenses': expenses,
        'b_total': b_total,
        's_total': s_total,
        'remaining': max(0.0, b_total - s_total),
        'budget_utilization': budget_utilization,
        'budget_bar_width': min(100, max(0, budget_utilization)),
        'expense_form': ExpenseInlineForm(),
        'my_progress': my_progress,
        'latest_my_report': latest_my_report,
        'contractor_display_name': request.user.full_name,
        'is_contractor_role': request.user.role in PROJECT_WORKER_ROLES,
        'can_update_project_status': (
            request.user.role == 'contractor'
            and contractor_assigned_to_project(request.user, project)
            and project.project_status not in ('completed', 'cancelled')
        ),
        'contractor_status_choices': _contractor_status_choices(project),
        'can_report_completion': any(
            value == 'completed' for value, _label in _contractor_status_choices(project)
        ),
        'is_officer': is_officer,
        'can_view_contract_documents': can_view_contract_documents,
        'contractor_record': user_contractors.first(),
    }
    return render(request, 'contractors/project_details.html', context)


# 🔹 Progress Report View
@login_required(login_url='login')
def upload_progress_report(request, project_id):
    project = get_object_or_404(Project, id=project_id)
    if not project_worker_assigned_to_project(request.user, project):
        return HttpResponseForbidden("Only assigned project delivery professionals can upload progress reports.")

    if request.method == "POST":
        form = ProgressReportForm(request.POST, request.FILES)
        if form.is_valid():
            report = form.save(commit=False)
            report.project = project
            report.created_by = request.user
            report.save()
            audit(request, 'created', report, project=project, changes={'title': report.report_title})
            messages.success(request, 'Progress report uploaded and added to the project record.')
            return redirect('project_details', pk=project.id)
        messages.error(request, 'Please correct the highlighted fields and upload again.')
    else:
        form = ProgressReportForm()
    reports = project.progress_reports.select_related('created_by').order_by('-created_at')[:5]
    return render(request, 'upload_progress_report.html', {'form': form, 'project': project, 'reports': reports})

# 🔹 Tender View
@login_required(login_url='login')
def upload_tender(request, project_id):
    project = get_object_or_404(Project, id=project_id)
    if request.method == "POST":
        form = TenderForm(request.POST, request.FILES)
        if form.is_valid():
            tender = form.save(commit=False)
            tender.project = project
            tender.save()
            return redirect('project_details', pk=project.id)
    else:
        form = TenderForm()
    return render(request, 'upload_tender.html', {'form': form, 'project': project})

# 🔹 Report Issue View

@login_required(login_url='login')
def issue_list(request):
    issues = ReportIssue.objects.select_related('project', 'user', 'assigned_to')
    if not (request.user.is_superuser or request.user.role in OFFICER_ROLES):
        issues = issues.filter(user=request.user)
    return render(request, 'issue_list.html', {'issues': issues.order_by('-created_at')})


def _issue_response_deadline(severity):
    policy = IssueResponsePolicy.objects.get(severity=severity)
    return timezone.now() + timedelta(hours=policy.target_hours)


@login_required(login_url='login')
def add_report_issue(request):
    form=ReportIssueForm()
    if request.method == "POST":
        form = ReportIssueForm(request.POST, request.FILES)
        if form.is_valid():
            issue = form.save(commit=False)
            issue.user = request.user
            try:
                issue.response_due_at = _issue_response_deadline(issue.severity)
            except IssueResponsePolicy.DoesNotExist:
                form.add_error(None, 'No response-time target is configured for this issue severity.')
            else:
                issue.save()

                # Save multiple evidence files (images, videos, documents)
                evidence_files = request.FILES.getlist('evidence_files')
                allowed_extensions = {
                    '.pdf', '.jpg', '.jpeg', '.png', '.gif', '.webp', '.mp4',
                    '.mov', '.avi', '.mkv', '.webm', '.doc', '.docx', '.xls', '.xlsx',
                    '.txt', '.csv',
                }
                evidence_saved = 0
                for upload in evidence_files:
                    extension = '.' + upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
                    if extension not in allowed_extensions:
                        form.add_error(None, f"Unsupported evidence type: {upload.name}")
                        continue
                    if upload.size > 20 * 1024 * 1024:
                        form.add_error(None, f"Evidence {upload.name} exceeds the 20 MB limit.")
                        continue
                    IssueEvidence.objects.create(
                        issue=issue,
                        uploaded_by=request.user,
                        file=upload,
                    )
                    evidence_saved += 1

                if form.errors:
                    return render(request, 'report_issue.html', {'form': form})

                audit(request, 'issue_reported', issue, project=issue.project)
                if issue.project.created_by:
                    notify(issue.project.created_by, 'issue', 'New project issue', issue.title, f'/issues/{issue.id}/')
                messages.success(request, f"Issue reported successfully{f' with {evidence_saved} evidence file(s)' if evidence_saved else ''}.")
                return redirect('issue_list')

    return render(request, 'report_issue.html', {'form': form})

@login_required(login_url='login')
def issue_detail(request, issue_id):
    issue = get_object_or_404(
        ReportIssue.objects.select_related('project', 'user', 'assigned_to').prefetch_related('evidence_files__uploaded_by'),
        id=issue_id,
    )
    is_officer = request.user.is_superuser or request.user.role in OFFICER_ROLES
    can_view = is_officer or issue.user_id == request.user.id
    if not can_view:
        return HttpResponseForbidden('You can only view your own reported issues.')

    if request.method == 'POST':
        if not is_officer:
            return HttpResponseForbidden('Only authorized staff can manage issue responses.')
        action = request.POST.get('action')
        if action == 'respond':
            response_text = request.POST.get('response', '').strip()
            is_internal = request.POST.get('is_internal') == 'on'
            if not response_text:
                messages.error(request, 'Enter a response before submitting.')
            elif len(response_text) > 10000:
                messages.error(request, 'The response must be 10,000 characters or fewer.')
            else:
                IssueResponse.objects.create(
                    issue=issue,
                    author=request.user,
                    response=response_text,
                    is_internal=is_internal,
                )
                audit(request, 'issue_response_added', issue, project=issue.project)
                if issue.user and not is_internal:
                    notify(
                        issue.user,
                        'issue',
                        'Update on your reported issue',
                        issue.title or 'Your issue received a response.',
                        reverse('issue_detail', args=[issue.pk]),
                    )
                messages.success(request, 'Issue response recorded.')
        elif action == 'manage':
            valid_statuses = {value for value, _label in ReportIssue.STATUS_CHOICES}
            status = request.POST.get('status', issue.status)
            assignee_id = request.POST.get('assigned_to', '').strip()
            resolution_notes = request.POST.get('resolution_notes', '').strip()
            if status not in valid_statuses:
                messages.error(request, 'Choose a valid issue status.')
            elif status in {'resolved', 'dismissed'} and not resolution_notes:
                messages.error(request, 'Add a resolution note before closing this issue.')
            else:
                issue.status = status
                issue.resolved = status in {'resolved', 'dismissed'}
                issue.closed_at = timezone.now() if issue.resolved else None
                issue.resolved_by = request.user if issue.resolved else None
                issue.resolution_notes = resolution_notes
                if assignee_id:
                    assignee = get_object_or_404(
                        User.objects.filter(
                            Q(role__in=OFFICER_ROLES) | Q(is_superuser=True)
                        ),
                        pk=assignee_id,
                    )
                    issue.assigned_to = assignee
                else:
                    issue.assigned_to = None
                issue.save(update_fields=[
                    'status', 'resolved', 'closed_at', 'resolved_by',
                    'resolution_notes', 'assigned_to', 'updated_at',
                ])
                audit(request, 'issue_status_updated', issue, project=issue.project,
                      changes={'status': issue.status, 'assigned_to': issue.assigned_to_id})
                messages.success(request, 'Issue assignment and status updated.')
        else:
            messages.error(request, 'Choose a valid issue action.')
        return redirect('issue_detail', issue_id=issue.pk)

    responses = issue.responses.select_related('author')
    if not is_officer:
        responses = responses.filter(is_internal=False)
    return render(request, 'issue_detail.html', {
        'issue': issue,
        'responses': responses,
        'is_officer': is_officer,
        'status_choices': ReportIssue.STATUS_CHOICES,
        'officers': User.objects.filter(
            Q(role__in=OFFICER_ROLES) | Q(is_superuser=True)
        ).order_by('name', 'username'),
    })


@login_required(login_url='login')
@role_required('official', 'admin', 'manager')
def government_agencies(request):
    agency_id = request.POST.get('agency_id') if request.method == 'POST' else request.GET.get('edit')
    agency = get_object_or_404(GovernmentAgency, pk=agency_id) if agency_id else None
    form = GovernmentAgencyForm(request.POST or None, instance=agency)
    if request.method == 'POST' and form.is_valid():
        agency = form.save()
        action = 'government_agency_updated' if agency_id else 'government_agency_created'
        audit(request, action, agency)
        verb = 'updated' if agency_id else 'added'
        messages.success(request, f'{agency.name} {verb} in the agency registry.')
        return redirect('government_agencies')
    return render(request, 'government_agencies.html', {
        'form': form,
        'editing_agency': agency,
        'agencies': GovernmentAgency.objects.all(),
    })


def project_inspections(request, pk):
    project = get_object_or_404(Project, pk=pk)
    is_officer = request.user.is_authenticated and (
        request.user.is_superuser or getattr(request.user, 'role', '') in OFFICER_ROLES
    )
    can_view = is_officer or user_assigned_to_project(request.user, project) or project.is_public
    if not can_view:
        return HttpResponseForbidden('You are not allowed to view this project inspection record.')
    form = ProjectInspectionForm(request.POST or None, request.FILES or None, project=project)
    if request.method == 'POST':
        if not is_officer:
            return HttpResponseForbidden('Only authorized staff can record independent site inspections.')
        if form.is_valid():
            inspection = form.save(commit=False)
            inspection.project = project
            inspection.inspected_by = request.user
            inspection.full_clean()
            inspection.save()
            audit(request, 'project_inspection_recorded', inspection, project=project,
                  changes={'outcome': inspection.outcome})
            messages.success(request, 'Independent site inspection recorded.')
            return redirect('project_inspections', pk=project.pk)
    inspections = project.inspections.select_related('stage', 'inspected_by').all()
    return render(request, 'project_inspections.html', {
        'project': project,
        'inspections': inspections,
        'form': form,
        'can_record_inspection': is_officer,
    })


def project_change_requests(request, pk):
    project = get_object_or_404(Project, pk=pk)
    can_request = user_assigned_to_project(request.user, project)
    can_review = request.user.is_authenticated and (
        request.user.is_superuser or getattr(request.user, 'role', '') in OFFICER_ROLES
    )
    if not (can_request or can_review or project.is_public):
        return HttpResponseForbidden('You are not allowed to view this project change history.')
    form = ProjectChangeRequestForm(
        request.POST or None,
        request.FILES or None,
        project=project,
        user=request.user,
    )
    if request.method == 'POST':
        if not can_request:
            return HttpResponseForbidden('Only project participants and assigned contractors can propose a change.')
        if form.is_valid():
            change = form.save(commit=False)
            change.project = project
            change.requested_by = request.user
            change.full_clean()
            change.save()
            audit(request, 'project_change_requested', change, project=project,
                  changes={'reason': change.reason})
            messages.success(request, 'Change proposal submitted for official review.')
            return redirect('project_change_requests', pk=project.pk)
    change_requests = project.change_requests.select_related(
        'requested_by', 'reviewed_by', 'tender'
    ).all()
    if not (can_request or can_review):
        change_requests = change_requests.filter(status='approved')
    return render(request, 'project_change_requests.html', {
        'project': project,
        'baseline': ProjectBaseline.objects.filter(project=project).first(),
        'change_requests': change_requests,
        'form': form,
        'can_request_change': can_request,
        'can_review_changes': can_review,
    })


@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
@require_POST
def review_project_change(request, change_id):
    change = get_object_or_404(
        ProjectChangeRequest.objects.select_related('project', 'tender'),
        pk=change_id,
        status='pending',
    )
    decision = request.POST.get('decision')
    comments = request.POST.get('reviewer_comments', '').strip()
    if decision not in {'approved', 'rejected'}:
        return HttpResponseBadRequest('Choose approve or reject.')
    if decision == 'rejected' and not comments:
        messages.error(request, 'A reason is required when rejecting a change request.')
        return redirect('project_change_requests', pk=change.project_id)
    if decision == 'approved' and change.proposed_contract_value is not None and not change.tender_id:
        messages.error(request, 'A tender must be linked before a contract value can be changed.')
        return redirect('project_change_requests', pk=change.project_id)

    with transaction.atomic():
        if decision == 'approved':
            project = Project.objects.select_for_update().get(pk=change.project_id)
            if change.proposed_budget is not None:
                project.project_Budgeting = change.proposed_budget
            if change.proposed_start_date is not None:
                project.start_date = change.proposed_start_date
            if change.proposed_end_date is not None:
                project.end_date = change.proposed_end_date
            project.clean()
            project.save()
            if change.proposed_contract_value is not None:
                change.tender.award_amount = change.proposed_contract_value
                change.tender.save(update_fields=['award_amount'])
        change.status = decision
        change.reviewed_by = request.user
        change.reviewed_at = timezone.now()
        change.reviewer_comments = comments
        change.save(update_fields=['status', 'reviewed_by', 'reviewed_at', 'reviewer_comments'])
        audit(request, f'project_change_{decision}', change, project=change.project,
              changes={'reason': change.reason, 'comments': comments})
    messages.success(request, f'Project change request {decision}.')
    return redirect('project_change_requests', pk=change.project_id)



# List all tenders
@login_required(login_url='login')
def tender_list(request):
    tenders = Tender.objects.all().select_related('project', 'awarded_to').prefetch_related('applications')
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:5]
    else:
        participants = Participation.objects.filter(user=request.user)

    is_officer = request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES)

    return render(request, 'tender_list.html', {
        'tenders': tenders,
        'participants': participants,
        'is_officer': is_officer,
    })

# View tender details with complete bids and awarded contractor integration
@login_required(login_url='login')
def tender_detail(request, tender_id):
    tender = get_object_or_404(Tender.objects.select_related('project', 'created_by', 'awarded_to'), id=tender_id)
    applications = tender.applications.select_related('applicant').order_by('-total_score', '-submitted_at')
    awarded_application = tender.applications.filter(status='awarded').select_related('applicant').first()
    award_recipient_phone = (
        (tender.awarded_to.phone if tender.awarded_to else '')
        or (awarded_application.applicant.phone_number if awarded_application and awarded_application.applicant else '')
        or (awarded_application.company_phone if awarded_application else '')
    )

    context = {
        'tender': tender,
        'applications': applications,
        'award_recipient_phone': award_recipient_phone,
        'applications_count': applications.count(),
        'is_officer': request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES),
        'can_award': request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in TENDER_AWARD_ROLES),
    }
    return render(request, 'tender_detail.html', context)


@login_required(login_url='login')
def apply_tender(request, pk):
    if request.user.role != 'contractor':
        messages.error(request, 'Sign in to a contractor account and apply from the Contractor Dashboard.')
        return redirect('contractor_performance')
    tender = get_object_or_404(Tender, id=pk)
    if tender.status not in {'published', 'open'} or (tender.closing_date and tender.closing_date < django_timezone.localdate()):
        messages.error(request, 'This tender is closed for applications.')
        return redirect('tender_detail', tender_id=tender.id)

    if TenderApplication.objects.filter(tender=tender, applicant=request.user).exists():
        messages.error(request, 'You have already submitted an application for this tender.')
        return redirect('track_application')

    contractor_profile = Contractor.objects.filter(email__iexact=request.user.email)
    if request.user.organization:
        contractor_profile = contractor_profile.filter(company__iexact=request.user.organization)
    contractor_profile = contractor_profile.first()
    profile_phone = (contractor_profile.phone if contractor_profile else '') or request.user.phone_number or ''
    form = TenderApplicationForm(
        request.POST or None,
        request.FILES or None,
        initial={
            'company_name': (contractor_profile.company if contractor_profile else '') or request.user.organization or request.user.get_full_name() or request.user.username,
            'company_email': request.user.email,
            'company_phone': profile_phone,
        },
    )
    form.fields['company_name'].widget.attrs['readonly'] = 'readonly'
    form.fields['company_email'].widget.attrs['readonly'] = 'readonly'
    if profile_phone:
        form.fields['company_phone'].widget.attrs['readonly'] = 'readonly'

    if form.is_valid():
        application = form.save(commit=False)
        application.tender = tender
        application.applicant = request.user
        # The signed-in contractor account owns the application. Use its account
        # identity for the award link and the registered contractor phone for SMS.
        application.company_name = (
            (contractor_profile.company if contractor_profile else '')
            or request.user.organization
            or application.company_name
            or request.user.get_full_name()
        )
        application.company_email = request.user.email
        application.company_phone = profile_phone or application.company_phone
        application.save()

        # Keep a contractor profile tied to this login, not merely to a company
        # name that another applicant may also use.
        if contractor_profile is None:
            contractor_profile = Contractor.objects.create(
                company=application.company_name or request.user.username,
                name=request.user.get_full_name() or application.company_name or request.user.username,
                email=request.user.email,
                phone=application.company_phone or '',
                location=tender.project.project_location if (tender.project and tender.project.project_location) else 'National',
                profile=request.user.profile if request.user.profile else None,
            )
        elif not contractor_profile.phone and application.company_phone:
            contractor_profile.phone = application.company_phone
            contractor_profile.save(update_fields=['phone'])

        audit(request, 'tender_application_submitted', application, project=tender.project)
        notify(tender.created_by, 'tender', 'New tender application', f'{application.company_name} applied for {tender.reference_number}.', f'/tenders/{tender.id}/')
        messages.success(request, "Your tender application has been submitted successfully!")
        return redirect('track_application')

    context = {
        'tender': tender,
        'form': form,
    }
    return render(request, 'apply_tender.html', context)

def calculate_financial_scores(tender):
    applications = tender.applications.all()

    if not applications.exists():
        return

    valid_bids = [app.bid_amount for app in applications if app.bid_amount is not None]
    if not valid_bids:
        return

    lowest_bid = float(min(valid_bids))

    for app in applications:
        bid = float(app.bid_amount or 0)
        if bid > 0:
            app.financial_score = (lowest_bid / bid) * 100.0
        else:
            app.financial_score = 0.0

        app.total_score = (float(app.technical_score or 0) * 0.7) + (float(app.financial_score or 0) * 0.3)
        app.save()


AWARD_TRACKING_STAGES = [
    'Contract Award & Mobilization',
    'Site Clearance & Land Preparation',
    'Foundation & Substructure',
    'Superstructure / Main Works',
    'Finishing & Fittings',
    'Inspection & Quality Assurance',
    'Handover & Completion',
]


def ensure_award_tracking_plan(project):
    """Create blank work stages for an awarded project; contractors define milestones."""
    created_stage_count = 0
    stages = list(project.stages.order_by('order', 'id'))
    if not stages:
        today = django_timezone.localdate()
        for order, stage_name in enumerate(AWARD_TRACKING_STAGES, start=1):
            stage = ProjectStage.objects.create(
                project=project,
                stage_name=stage_name,
                description='Record work, evidence, progress, and blockers for this delivery phase.',
                start_date=today if order == 1 else None,
                progress_percentage=0,
                status='in_progress' if order == 1 else 'not_started',
                is_current=(order == 1),
                order=order,
            )
            stages.append(stage)
            created_stage_count += 1

    current_stage = next((stage for stage in stages if stage.status == 'in_progress'), None)
    if current_stage is None:
        current_stage = next((stage for stage in stages if stage.status == 'not_started'), None)
        if current_stage:
            current_stage.status = 'in_progress'
            current_stage.start_date = current_stage.start_date or django_timezone.localdate()
            current_stage.save(update_fields=['status', 'start_date'])
    if current_stage and not current_stage.is_current:
        ProjectStage.objects.filter(project=project, is_current=True).exclude(pk=current_stage.pk).update(is_current=False)
        current_stage.is_current = True
        current_stage.save(update_fields=['is_current'])
    return created_stage_count, 0

@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def evaluate_tender(request, tender_id):
    tender = get_object_or_404(Tender, id=tender_id)
    applications = tender.applications.all()

    if tender.status in ('awarded', 'cancelled'):
        messages.error(request, 'This tender is already awarded or cancelled and cannot be evaluated.')
        return redirect('tender_detail', tender_id=tender.id)

    if request.method == "POST":
        for app in applications:
            score = request.POST.get(f"tech_{app.id}")
            if score:
                try:
                    app.technical_score = float(score)
                    app.save()
                except (ValueError, TypeError):
                    pass

        # 🔥 Auto calculate financial + total
        calculate_financial_scores(tender)
        tender.status = 'evaluating'
        tender.save(update_fields=['status'])
        audit(request, 'tender_evaluated', tender, project=tender.project)
        messages.success(request, "Tender evaluation scores updated successfully.")

        return redirect('evaluate_tender', tender_id=tender.id)

    return render(request, 'evaluate_tender.html', {
        'tender': tender,
        'applications': applications
    })

@login_required(login_url='login')
@role_required(*TENDER_AWARD_ROLES)
def award_tender(request, tender_id):
    tender = get_object_or_404(Tender, id=tender_id)
    if request.method != 'POST':
        return HttpResponseBadRequest('Tender awards must be submitted with POST.')
    if tender.status == 'awarded':
        messages.info(request, 'This tender is already awarded. Use the award SMS action to resend a message.')
        return redirect('tender_detail', tender_id=tender.id)
    sms_text = (request.POST.get('award_message') or '').strip()
    if not sms_text:
        messages.error(request, 'Write the message that will be sent to the successful contractor.')
        return redirect('tender_detail', tender_id=tender.id)
    if len(sms_text) > 500:
        messages.error(request, 'Award message must be 500 characters or fewer.')
        return redirect('tender_detail', tender_id=tender.id)

    with transaction.atomic():
        app_id = request.POST.get('application_id')
        if app_id:
            winner = get_object_or_404(TenderApplication, id=app_id, tender=tender)
        else:
            winner = tender.applications.order_by('-total_score', 'submitted_at').first()

        if not winner:
            messages.error(request, 'This tender has no applications to award.')
            return redirect('tender_detail', tender_id=tender.id)

        # Blacklist guard: a disqualified supplier must never win public work,
        # whether they applied under their company name or their company email.
        blacklisted = blacklisted_contractor_for_application(winner)
        if blacklisted:
            audit(
                request,
                'tender_award_blocked_blacklist',
                tender,
                project=tender.project,
                changes={'application_id': winner.id, 'contractor_id': blacklisted.id,
                         'blacklist_reason': blacklisted.blacklist_reason or 'No reason recorded'},
            )
            messages.error(
                request,
                f"Award blocked: the supplier '{blacklisted.company or blacklisted.name}' "
                f"is blacklisted ({blacklisted.blacklist_reason or 'no reason recorded'})."
            )
            return redirect('tender_detail', tender_id=tender.id)

        tender.applications.exclude(pk=winner.pk).update(status='rejected')
        winner.status = 'awarded'
        winner.save(update_fields=['status'])

        # Auto Link or Create Contractor profile
        company_name = winner.company_name or (winner.applicant.get_full_name() if winner.applicant else 'Contractor Company')
        contractor = None
        if winner.applicant:
            applicant_profiles = Contractor.objects.filter(email__iexact=winner.applicant.email)
            if winner.applicant.organization:
                applicant_profiles = applicant_profiles.filter(company__iexact=winner.applicant.organization)
            contractor = applicant_profiles.first()
        if not contractor:
            contractor = Contractor.objects.filter(company__iexact=company_name).first()
        if not contractor and winner.applicant:
            contractor = Contractor.objects.filter(email__iexact=winner.applicant.email).first()
        if not contractor:
            contractor = Contractor.objects.create(
                company=company_name,
                name=(winner.applicant.get_full_name() if winner.applicant and winner.applicant.get_full_name() else company_name),
                email=(winner.applicant.email if winner.applicant else winner.company_email or ''),
                phone=((winner.applicant.phone_number if winner.applicant else '') or winner.company_phone or ''),
                location=(tender.project.project_location if (tender.project and tender.project.project_location) else 'National'),
                profile=(winner.applicant.profile if winner.applicant and winner.applicant.profile else None),
            )

        if tender.project:
            contractor.projects.add(tender.project)
            tender.project.project_contractor = contractor.company or contractor.name
            tender.project.save(update_fields=['project_contractor'])

        tender.status = 'awarded'
        tender.awarded_to = contractor
        tender.award_date = django_timezone.localdate()
        tender.award_amount = winner.bid_amount
        tender.save(update_fields=['status', 'awarded_to', 'award_date', 'award_amount'])

        created_stage_count = 0
        created_milestone_count = 0
        if tender.project:
            created_stage_count, created_milestone_count = ensure_award_tracking_plan(tender.project)
            if tender.project.project_status not in {'completed', 'cancelled'}:
                if tender.project.project_status == 'delayed':
                    apply_status_change(tender.project, 'ongoing', actor=request.user, source='award')
                else:
                    refresh_project_status(tender.project, actor=request.user, source='award')

    audit(request, 'tender_awarded', tender, project=tender.project, changes={
        'application_id': winner.id,
        'contractor_id': contractor.id,
        'tracking_stages_created': created_stage_count,
        'tracking_milestones_created': created_milestone_count,
        'project_status': tender.project.project_status if tender.project else None,
    })
    notify(winner.applicant, 'tender', 'Tender awarded', sms_text, '/track_application/')
    recipient_phone = (
        (request.POST.get('recipient_phone') or '').strip()
        or contractor.phone
        or (winner.applicant.phone_number if winner.applicant else '')
        or winner.company_phone
    )
    try:
        delivery = send_africastalking_sms(recipient_phone, sms_text)
    except AfricaTalkingError as exc:
        logger.warning('Award SMS for tender %s was not sent: %s', tender.reference_number, exc)
        messages.warning(request, f'The tender was awarded, but the SMS was not sent: {exc}')
        audit(
            request, 'tender_award_sms_failed', tender, project=tender.project,
            changes={'application_id': winner.pk, 'phone_last_four': (recipient_phone or '')[-4:], 'reason': str(exc), 'message': sms_text},
        )
    else:
        audit(
            request, 'tender_award_sms_sent', tender, project=tender.project,
            changes={'application_id': winner.pk, 'phone_last_four': delivery['recipient'][-4:], 'provider_status': delivery['status'], 'message': sms_text},
        )
    messages.success(request, f'Tender {tender.reference_number} successfully awarded to {contractor.company or contractor.name}!')
    return redirect('tender_detail', tender_id=tender.id)


@login_required(login_url='login')
@role_required(*TENDER_AWARD_ROLES)
@require_POST
def resend_tender_award_sms(request, tender_id):
    tender = get_object_or_404(Tender.objects.select_related('awarded_to', 'project'), pk=tender_id)
    if tender.status != 'awarded':
        messages.error(request, 'This tender has not been awarded yet.')
        return redirect('tender_detail', tender_id=tender.pk)
    winner = tender.applications.filter(status='awarded').select_related('applicant').first()
    if not winner:
        messages.error(request, 'No successful application was found for this award.')
        return redirect('tender_detail', tender_id=tender.pk)

    contractor = tender.awarded_to
    sms_text = (request.POST.get('award_message') or '').strip()
    if not sms_text:
        messages.error(request, 'Write the message to send to the successful contractor.')
        return redirect('tender_detail', tender_id=tender.pk)
    if len(sms_text) > 500:
        messages.error(request, 'Award message must be 500 characters or fewer.')
        return redirect('tender_detail', tender_id=tender.pk)
    recipient_phone = (
        (request.POST.get('recipient_phone') or '').strip()
        or (contractor.phone if contractor else '')
        or (winner.applicant.phone_number if winner.applicant else '')
        or winner.company_phone
    )
    try:
        delivery = send_africastalking_sms(recipient_phone, sms_text)
    except AfricaTalkingError as exc:
        logger.warning('Award SMS retry for tender %s was not sent: %s', tender.reference_number, exc)
        audit(
            request, 'tender_award_sms_failed', tender, project=tender.project,
            changes={'application_id': winner.pk, 'phone_last_four': (recipient_phone or '')[-4:], 'reason': str(exc)},
        )
        messages.error(request, f'The SMS could not be sent: {exc}')
    else:
        audit(
            request, 'tender_award_sms_sent', tender, project=tender.project,
            changes={'application_id': winner.pk, 'phone_last_four': delivery['recipient'][-4:], 'provider_status': delivery['status']},
        )
        messages.success(request, 'The award SMS was accepted by Africa\'s Talking.')
    return redirect('tender_detail', tender_id=tender.pk)

# Add a new tender
@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def add_tender(request):
    pr = Project.objects.all()
    form = TenderForm(request.POST or None, request.FILES or None)

    if request.method == "POST" and form.is_valid():
        tender = form.save(commit=False)
        tender.created_by = request.user
        if not tender.status or tender.status == 'draft':
            tender.status = 'published'
        tender.save()
        messages.success(request, "New tender created successfully.")
        return redirect('tender_list')

    return render(request, 'tender_form.html', {'form': form, 'pr': pr, 'title': 'Add New Tender'})

# Update an existing tender
@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def update_tender(request, tender_id):
    tender = get_object_or_404(Tender, id=tender_id)
    pr = Project.objects.all()
    if request.method == "POST":
        form = TenderForm(request.POST, request.FILES, instance=tender)
        if form.is_valid():
            form.save()
            messages.success(request, "Tender updated successfully.")
            return redirect('tender_list')
    else:
        form = TenderForm(instance=tender)
    return render(request, 'tender_form.html', {'form': form, 'pr': pr, 'title': 'Update Tender', 'tender': tender})

# Delete a tender
@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def delete_tender(request, tender_id):
    tender = get_object_or_404(Tender, id=tender_id)
    if request.method == "POST":
        tender.delete()
        messages.success(request, "Tender deleted successfully.")
        return redirect('tender_list')
    return _render_delete_confirmation(
        request,
        'confirm_delete.html',
        title='Delete this tender?',
        kind='Tender',
        name=tender.title or tender.reference_number,
        return_url=reverse('tender_list'),
        details=[
            ('Reference', tender.reference_number),
            ('Project', tender.project.project_title if tender.project_id else None),
            ('Status', tender.get_status_display()),
        ],
        warning='The tender and its procurement record will be permanently removed.',
    )


@login_required(login_url='login')
def comment_list(request):
    comments = Comment.objects.select_related('user', 'project').order_by('-created_at')
    return render(request, 'comment_list.html', {'comments': comments})


# ── Community Discussion ──────────────────────────────────────────────
@login_required(login_url='login')
def community_discussion(request):
    topics = DiscussionTopic.objects.select_related('author', 'project').all()
    tag_filter = request.GET.get('tag', 'all')
    query = (request.GET.get('q') or '').strip()
    if tag_filter and tag_filter != 'all':
        topics = topics.filter(tag=tag_filter)
    if query:
        topics = topics.filter(Q(title__icontains=query) | Q(body__icontains=query))
    topics = topics.annotate(num_replies=Count('replies'))

    if request.method == 'POST':
        title = (request.POST.get('title') or '').strip()
        body = (request.POST.get('body') or '').strip()
        tag = request.POST.get('tag') or 'general'
        if title and body:
            DiscussionTopic.objects.create(
                title=title, body=body, tag=tag,
                author=request.user,
                project_id=request.POST.get('project') or None,
            )
            messages.success(request, 'Your discussion topic has been posted.')
        else:
            messages.error(request, 'A title and message are required to start a discussion.')
        return redirect('community_discussion')

    return render(request, 'community_discussion.html', {
        'topics': topics,
        'projects': Project.objects.filter(is_public=True).order_by('project_title'),
        'active_tag': tag_filter,
        'query': query,
        'topic_tags': DiscussionTopic.TOPIC_TAGS,
        'reply_total': DiscussionReply.objects.count(),
    })


@login_required(login_url='login')
def discussion_thread(request, pk):
    topic = get_object_or_404(DiscussionTopic.objects.select_related('author', 'project'), pk=pk)
    replies = topic.replies.select_related('author').all()

    if request.method == 'POST':
        if topic.is_closed:
            messages.error(request, 'This discussion has been closed to new replies.')
            return redirect('discussion_thread', pk=pk)
        content = (request.POST.get('content') or '').strip()
        if content:
            DiscussionReply.objects.create(topic=topic, author=request.user, content=content)
            messages.success(request, 'Reply posted.')
        return redirect('discussion_thread', pk=pk)

    return render(request, 'discussion_thread.html', {
        'topic': topic,
        'replies': replies,
    })


@login_required(login_url='login')
def discussion_close(request, pk):
    if not (request.user.is_superuser or request.user.is_staff or request.user.role in OFFICER_ROLES):
        messages.error(request, 'You do not have permission to close discussions.')
        return redirect('discussion_thread', pk=pk)
    topic = get_object_or_404(DiscussionTopic, pk=pk)
    topic.is_closed = not topic.is_closed
    topic.save(update_fields=['is_closed'])
    messages.success(request, f'Discussion {"closed" if topic.is_closed else "reopened"}.')
    return redirect('discussion_thread', pk=pk)
# ── end Community Discussion ─────────────────────────────────────────


@login_required(login_url='login')
def add_comment(request, pk):
    project = get_object_or_404(Project, id=pk)
    if request.method == 'POST':
        form = CommentForm(request.POST)
        if form.is_valid():
            comment = form.save(commit=False)
            comment.project = project
            comment.user = request.user
            comment.save()
            audit(request, 'created', comment, project=project, changes={'content': comment.content})
            messages.success(request, 'Comment added successfully!')
            return redirect('project_details', pk=project.id)
    else:
        form = CommentForm()

    return render(request, "add_comment.html", {
        'project': project,
        'form': form
    })
@login_required(login_url='login')
def AuditLogs(request):
    query = request.GET.get('q', '').strip()
    action_filter = request.GET.get('action', '').strip()
    project_filter = request.GET.get('project', '').strip()
    suppression_filter = request.GET.get('suppression', 'visible').strip()  # visible | suppressed | all

    auditing = AuditLog.objects.select_related('user', 'project').all().order_by('-timestamp')

    if suppression_filter == 'visible':
        auditing = auditing.filter(is_suppressed=False)
    elif suppression_filter == 'suppressed':
        auditing = auditing.filter(is_suppressed=True)
    # 'all' shows everything, including hidden records.

    if query:
        auditing = auditing.filter(
            Q(action__icontains=query) |
            Q(user__username__icontains=query) |
            Q(user__email__icontains=query) |
            Q(model_name__icontains=query) |
            Q(project__project_title__icontains=query) |
            Q(ip_address__icontains=query)
        )

    if action_filter:
        auditing = auditing.filter(action=action_filter)

    if project_filter:
        auditing = auditing.filter(project_id=project_filter)

    total_audits = auditing.count()
    today = django_timezone.now().date()
    today_count = AuditLog.objects.filter(timestamp__date=today).count()
    active_users = AuditLog.objects.values('user').distinct().count()
    unique_actions = AuditLog.objects.values('action').distinct().count()
    suppressed_count = AuditLog.objects.filter(is_suppressed=True).count()

    paginator = Paginator(auditing, 15)
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)

    distinct_actions = AuditLog.objects.values_list('action', flat=True).distinct()
    projects = Project.objects.order_by('project_title')

    context = {
        'auditing': page_obj,
        'total_audits': total_audits,
        'today_count': today_count,
        'active_users': active_users,
        'unique_actions': unique_actions,
        'suppressed_count': suppressed_count,
        'suppression_filter': suppression_filter,
        'suppression_choices': [('visible', 'Visible only'), ('suppressed', 'Hidden only'), ('all', 'All records')],
        'query': query,
        'action_filter': action_filter,
        'project_filter': project_filter,
        'distinct_actions': distinct_actions,
        'projects': projects,
    }
    return render(request, 'audit.html', context)


@login_required(login_url='login')
def add_audit(request):
    form = AuditLogForm(request.POST or None, request.FILES or None)
    if request.method == 'POST':
        if form.is_valid():
            audit_log = form.save(commit=False)
            if not audit_log.user and request.user.is_authenticated:
                audit_log.user = request.user
            if not audit_log.ip_address:
                x_forwarded_for = request.META.get('HTTP_X_FORWARDED_FOR')
                if x_forwarded_for:
                    ip = x_forwarded_for.split(',')[0].strip()
                else:
                    ip = request.META.get('REMOTE_ADDR') or '127.0.0.1'
                audit_log.ip_address = ip
            audit_log.save()
            messages.success(request, 'Audit log entry created successfully.')
            return redirect('AuditLog')
        else:
            messages.error(request, 'Failed to save audit log. Please check the form errors below.')

    return render(request, 'add_audit.html', {'form': form, 'projects': Project.objects.order_by('project_title')})


@login_required(login_url='login')
def audit_details(request, pk):
    audit_item = get_object_or_404(AuditLog.objects.select_related('user', 'project'), id=pk)
    if request.method == 'POST':
        action = request.POST.get('action', 'edit')
        if action == 'suppress':
            if not (request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES)):
                messages.error(request, 'You do not have permission to hide audit records.')
                return redirect('audit_details', pk=pk)
            reason = request.POST.get('suppression_reason') or None
            note = request.POST.get('suppression_note', '').strip() or None
            if not reason:
                messages.error(request, 'A suppression reason is required to hide an audit record.')
                return redirect('audit_details', pk=pk)
            audit_item.suppress(request.user, reason=reason, note=note)
            audit(request, 'audit_suppressed', audit_item,
                  changes={'is_suppressed': True, 'suppressed_by': request.user.username,
                           'suppression_reason': reason})
            messages.success(request, f'Audit record #{audit_item.id} hidden from the public trail.')
            return redirect('AuditLog')
        elif action == 'restore':
            if not (request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES)):
                messages.error(request, 'You do not have permission to restore audit records.')
                return redirect('audit_details', pk=pk)
            audit_item.restore(request.user)
            audit(request, 'audit_restored', audit_item,
                  changes={'is_suppressed': False, 'restored_by': request.user.username})
            messages.success(request, f'Audit record #{audit_item.id} restored to the visible trail.')
            return redirect('audit_details', pk=pk)
        else:
            form = AuditLogForm(request.POST, request.FILES, instance=audit_item)
            if form.is_valid():
                form.save()
                messages.success(request, 'Audit log updated successfully.')
                return redirect('AuditLog')
    else:
        form = AuditLogForm(instance=audit_item)

    context = {
        'audit_details': audit_item,
        'form': form,
        'can_manage_audit': request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES),
        'reason_choices': AuditLog.SUPPRESSION_REASONS,
    }
    return render(request, 'audit_details.html', context)


@login_required(login_url='login')
def delete_audit(request, pk):
    audit_item = get_object_or_404(AuditLog, id=pk)
    if not (request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES)):
        messages.error(request, "You do not have permission to manage audit records.")
        return redirect('AuditLog')

    if request.method == 'POST':
        action = request.POST.get('action', 'suppress')
        reason = request.POST.get('suppression_reason') or None
        note = request.POST.get('suppression_note', '').strip() or None
        if action == 'restore':
            audit_item.restore(request.user)
            audit(request, 'audit_restored', audit_item,
                  changes={'is_suppressed': False, 'restored_by': request.user.username})
            messages.success(request, f'Audit record #{audit_item.id} restored to the visible trail.')
        else:
            if not reason:
                messages.error(request, 'A suppression reason is required to hide an audit record.')
                return redirect('AuditLog')
            audit_item.suppress(request.user, reason=reason, note=note)
            audit(request, 'audit_suppressed', audit_item,
                  changes={'is_suppressed': True, 'suppressed_by': request.user.username,
                           'suppression_reason': reason})
            messages.success(request, f'Audit record #{audit_item.id} hidden from the public trail.')
        return redirect('AuditLog')

    return render(request, 'audit_suppress.html', {
        'audit_item': audit_item,
        'reason_choices': AuditLog.SUPPRESSION_REASONS,
        'title': 'Hide Audit Record',
    })

# 🔹 List All Project Stages

@login_required(login_url='login')
def projectstage(request):
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    stages = ProjectStage.objects.select_related('project').all()

    # Search & Filtering
    q = request.GET.get('q', '').strip()
    project_id = request.GET.get('project', '').strip()
    stage_name = request.GET.get('stage_name', '').strip()

    if q:
        stages = stages.filter(
            Q(project__project_title__icontains=q) |
            Q(description__icontains=q) |
            Q(stage_name__icontains=q)
        )

    if project_id and project_id.isdigit():
        stages = stages.filter(project_id=int(project_id))

    if stage_name:
        stages = stages.filter(stage_name=stage_name)

    stages = stages.order_by('order', '-start_date')
    paginator = Paginator(stages, 9)
    stages = paginator.get_page(request.GET.get('page'))

    context = {
        'stages': stages,
        'paginator': paginator,
        'total_stages': paginator.count,
        'can_manage_project_work': request.user.role in PROJECT_WORKER_ROLES,
        'participants': participants,
        'q': q,
        'selected_project': project_id,
        'selected_stage_name': stage_name,
        'projects': Project.objects.order_by('project_title'),
        'stage_choices': ProjectStage.STAGES,
    }
    return render(request, 'projectstage_list.html', context)

# 🔹 View Project Stage Details
@login_required(login_url='login')
def projectstage_details(request, pk):
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    stage = get_object_or_404(ProjectStage.objects.select_related('project'), pk=pk)
    return render(request, 'projectstage_detail.html', {
        'stage': stage,
        'participants': participants,
        'can_manage_project_work': project_worker_assigned_to_project(request.user, stage.project),
    })


@login_required(login_url='login')
def ProjectStageCreate(request):
    if getattr(request.user, 'role', None) not in PROJECT_WORKER_ROLES:
        return HttpResponseForbidden("Only project delivery professionals can add project stages.")

    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    initial = {}
    if request.GET.get('project'):
        initial['project'] = request.GET.get('project')

    if request.method == 'POST':
        form = ProjectStageForm(request.POST, request.FILES)
        form.fields['project'].queryset = assigned_projects(request.user)
        if form.is_valid():
            stage = form.save(commit=False)
            if not project_worker_assigned_to_project(request.user, stage.project):
                return HttpResponseForbidden("You can only add stages to projects assigned to you.")
            stage.sync_status()
            stage.save()
            audit(request, 'created', stage, project=stage.project, changes={'stage_name': stage.stage_name})
            messages.success(request, f"Project stage '{stage.stage_name}' created successfully.")
            return redirect('projectstage_list')
    else:
        form = ProjectStageForm(initial=initial)
        form.fields['project'].queryset = assigned_projects(request.user)

    context = {'form': form, 'participants': participants}
    return render(request, 'projectstage_form.html', context)

# 🔹 Update Project Stage
@login_required(login_url='login')
def ProjectStageUpdate(request, pk):
    if request.user.is_superuser:
        participants = Participation.objects.all().order_by('-joined_at')[:4]
    else:
        participants = Participation.objects.filter(user=request.user)

    updatestage = get_object_or_404(ProjectStage.objects.select_related('project'), pk=pk)
    if not project_worker_assigned_to_project(request.user, updatestage.project):
        return HttpResponseForbidden("Only an assigned project delivery professional can edit this project stage.")
    if request.method == 'POST':
        form = ProjectStageForm(request.POST, request.FILES, instance=updatestage)
        form.fields['project'].queryset = assigned_projects(request.user)
        if form.is_valid():
            stage = form.save(commit=False)
            if not project_worker_assigned_to_project(request.user, stage.project):
                return HttpResponseForbidden("You can only edit stages for projects assigned to you.")
            stage.sync_status()
            stage.save()
            refresh_project_status(stage.project, actor=request.user)
            audit(request, 'updated', stage, project=stage.project, changes={'stage_name': stage.stage_name, 'status': stage.status})
            messages.success(request, f"Project stage '{stage.stage_name}' updated successfully.")
            return redirect('projectstage_list')
    else:
        form = ProjectStageForm(instance=updatestage)
        form.fields['project'].queryset = assigned_projects(request.user)

    context = {'form': form, 'participants': participants, 'updatestage': updatestage, 'stage': updatestage}
    return render(request, 'projectstage_update.html', context)




# 🔹 Delete Project Stage
@login_required(login_url='login')
def ProjectStageDelete(request, pk):
    stage = get_object_or_404(ProjectStage.objects.select_related('project'), id=pk)
    if not project_worker_assigned_to_project(request.user, stage.project):
        return HttpResponseForbidden("Only an assigned project delivery professional can delete this project stage.")
    if request.method == 'POST':
        stage_title = f"{stage.project.project_title} - {stage.stage_name}"
        audit(request, 'deleted', stage, project=stage.project, changes={'stage_name': stage.stage_name})
        stage.delete()
        messages.success(request, f"Project stage '{stage_title}' deleted successfully.")
        return redirect('projectstage_list')

    return _render_delete_confirmation(
        request,
        'projectstage_confirm_delete.html',
        title='Delete this project stage?',
        kind='Project stage',
        name=stage.stage_name,
        return_url=reverse('projectstage_list'),
        details=[
            ('Project', stage.project.project_title),
            ('Status', stage.get_status_display()),
            ('Progress', f'{stage.progress_percentage}%'),
        ],
        warning='This stage, its progress, and any associated records may be permanently removed.',
    )

@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def sms_dashboard(request):
    contractors = Contractor.objects.exclude(phone__isnull=True).exclude(phone='').order_by('company', 'name')
    users = User.objects.filter(role__in=('citizen', 'contractor')).exclude(
        phone_number__isnull=True,
    ).exclude(phone_number='').order_by('name', 'username')
    return render(request, 'sms/intergration.html', {
        'sms_contractors': contractors,
        'sms_users': users,
        'sms_projects': Project.objects.order_by('-id')[:300],
        'sms_tenders': Tender.objects.select_related('project', 'awarded_to').order_by('-created_at')[:300],
        'sms_configured': bool(settings.AFRICASTALKING_USERNAME and settings.AFRICASTALKING_API_KEY),
    })


@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def send_sms_report(request):
    if request.method != 'POST':
        return redirect('sms_dashboard')

    message_text = (request.POST.get('message') or '').strip()
    recipient_value = (request.POST.get('recipient') or '').strip()
    if not message_text or len(message_text) > 500:
        messages.error(request, 'Enter a message of 1 to 500 characters.')
        return redirect('sms_dashboard')

    recipient_obj = request.user
    recipient_name = ''
    phone = ''
    try:
        kind, raw_id = recipient_value.split(':', 1)
        if kind == 'contractor':
            recipient_obj = get_object_or_404(Contractor, pk=int(raw_id))
            phone = recipient_obj.phone or ''
            recipient_name = recipient_obj.company or recipient_obj.name or 'Contractor'
        elif kind == 'user':
            recipient_obj = get_object_or_404(User, pk=int(raw_id))
            phone = recipient_obj.phone_number or ''
            recipient_name = recipient_obj.get_full_name() or recipient_obj.username
        elif kind == 'manual':
            phone = (request.POST.get('phone') or '').strip()
            recipient_name = 'External contact'
        else:
            raise ValueError
    except (ValueError, TypeError):
        messages.error(request, 'Choose a client or enter a phone number.')
        return redirect('sms_dashboard')

    if not phone:
        messages.error(request, 'This client has no phone number. Add one to their profile first.')
        return redirect('sms_dashboard')

    association_obj = None
    project = None
    association_value = (request.POST.get('association') or '').strip()
    try:
        association_kind, raw_id = association_value.split(':', 1)
        if association_kind == 'project':
            project = get_object_or_404(Project, pk=int(raw_id))
            association_obj = project
        elif association_kind == 'tender':
            association_obj = get_object_or_404(Tender.objects.select_related('project'), pk=int(raw_id))
            project = association_obj.project
        elif association_value:
            raise ValueError
    except (ValueError, TypeError):
        messages.error(request, 'Choose a valid project or tender association.')
        return redirect('sms_dashboard')

    try:
        delivery = send_africastalking_sms(phone, message_text)
    except AfricaTalkingError as exc:
        logger.warning('SMS send failed for %s: %s', recipient_name, exc)
        messages.error(request, f'The SMS was not sent: {exc}')
        return redirect('sms_dashboard')

    audit(
        request, 'client_sms_sent', association_obj or recipient_obj, project=project,
        changes={
            'recipient': recipient_name,
            'phone_last_four': delivery['recipient'][-4:],
            'provider_status': delivery['status'],
            'message': message_text,
            'association': (f'{association_obj.__class__.__name__}:{association_obj.pk}' if association_obj else ''),
        },
    )
    messages.success(request, f'SMS accepted by Africa\'s Talking for {recipient_name}.')
    return redirect('sms_dashboard')


def check_project_status(request):
    code = request.GET.get('code')

    # Dummy response
    context = {
        "code": code,
        "status": "65% Complete"
    }
    return render(request, 'sms/status.html', context)

@login_required(login_url='login')
def regional_analysis(request):
    regions = list(Project.objects.exclude(project_location__isnull=True).exclude(project_location='').values_list('project_location', flat=True).distinct().order_by('project_location'))

    region1 = request.GET.get('region1')
    region2 = request.GET.get('region2')

    # Default to top regions if not specified
    if not region1 and len(regions) > 0:
        region1 = regions[0]
    if not region2 and len(regions) > 1:
        region2 = regions[1]

    def get_region_data(region_name):
        if region_name:
            projects = Project.objects.filter(project_location=region_name)
        else:
            projects = Project.objects.all()

        total_projects = projects.count()
        if total_projects == 0:
            return {
                "name": region_name or "National Average",
                "total": 0,
                "completed": 0,
                "ongoing": 0,
                "delayed": 0,
                "upcoming": 0,
                "stalled": 0,
                "suspended": 0,
                "cancelled": 0,
                "completion_rate": 0.0,
                "total_allocated": 0.0,
                "total_spent": 0.0,
                "budget_remaining": 0.0,
                "budget_utilization": 0.0,
                "avg_project_budget": 0.0,
                "avg_risk_score": 0.0,
                "high_risk_count": 0,
                "reported_issues": 0,
                "open_issues": 0,
                "resolved_issues": 0,
                "citizen_requests": 0,
                "comments_count": 0,
                "top_projects": [],
                "sector_labels": [],
                "sector_values": [],
                "projects_list": [],
            }

        completed = projects.filter(project_status='completed').count()
        ongoing = projects.filter(project_status='ongoing').count()
        delayed = projects.filter(project_status='delayed').count()
        upcoming = projects.filter(project_status='upcoming').count()
        stalled = projects.filter(project_status='stalled').count()
        suspended = projects.filter(project_status='suspended').count()
        cancelled = projects.filter(project_status='cancelled').count()

        financials = projects.aggregate(
            allocated=Coalesce(Sum('project_Budgeting'), 0.0, output_field=FloatField()),
            spent=Coalesce(Sum('amount_spent'), 0.0, output_field=FloatField()),
            avg_risk=Coalesce(Avg('ai_risk_score'), 0.0, output_field=FloatField()),
        )

        total_allocated = float(financials['allocated'] or 0)
        total_spent = float(financials['spent'] or 0)
        budget_remaining = max(0.0, total_allocated - total_spent)
        budget_utilization = round((total_spent / total_allocated * 100), 1) if total_allocated > 0 else 0.0
        completion_rate = round((completed / total_projects * 100), 1) if total_projects > 0 else 0.0
        avg_project_budget = round(total_allocated / total_projects, 2) if total_projects > 0 else 0.0

        high_risk_count = projects.filter(
            Q(priority='critical') | Q(priority='high') | Q(ai_risk_score__gte=7.0)
        ).count()

        # Issues & Engagement
        issues = ReportIssue.objects.filter(project__in=projects)
        total_issues = issues.count()
        resolved_issues = issues.filter(Q(status='resolved') | Q(resolved=True)).count()
        open_issues = total_issues - resolved_issues

        if region_name:
            requests_count = GovernmentRequest.objects.filter(location__icontains=region_name).count()
        else:
            requests_count = GovernmentRequest.objects.count()

        comments_count = Comment.objects.filter(project__in=projects).count()

        # Sector / Category distribution
        category_qs = projects.values('category__name').annotate(count=Count('id')).order_by('-count')[:6]
        sector_labels = [c['category__name'] or 'General' for c in category_qs]
        sector_values = [c['count'] for c in category_qs]

        # Top projects
        top_projects = list(projects.select_related('category').order_by('-project_Budgeting')[:5])
        projects_list = list(projects.select_related('category').order_by('-created_at')[:8])

        return {
            "name": region_name or "National Average",
            "total": total_projects,
            "completed": completed,
            "ongoing": ongoing,
            "delayed": delayed,
            "upcoming": upcoming,
            "stalled": stalled,
            "suspended": suspended,
            "cancelled": cancelled,
            "completion_rate": completion_rate,
            "total_allocated": total_allocated,
            "total_spent": total_spent,
            "budget_remaining": budget_remaining,
            "budget_utilization": budget_utilization,
            "avg_project_budget": avg_project_budget,
            "avg_risk_score": round(float(financials['avg_risk'] or 0), 1),
            "high_risk_count": high_risk_count,
            "reported_issues": total_issues,
            "open_issues": open_issues,
            "resolved_issues": resolved_issues,
            "citizen_requests": requests_count,
            "comments_count": comments_count,
            "top_projects": top_projects,
            "sector_labels": sector_labels,
            "sector_values": sector_values,
            "projects_list": projects_list,
        }

    data1 = get_region_data(region1) if region1 else None
    data2 = get_region_data(region2) if region2 else None
    national_data = get_region_data(None)

    all_regions_summary = []
    total_regional_capital = 0.0
    for reg in regions:
        reg_projects = Project.objects.filter(project_location=reg)
        c_tot = reg_projects.count()
        if c_tot == 0:
            continue
        c_comp = reg_projects.filter(project_status='completed').count()
        c_del = reg_projects.filter(project_status='delayed').count()
        c_fin = reg_projects.aggregate(
            alloc=Coalesce(Sum('project_Budgeting'), 0.0, output_field=FloatField()),
            spent=Coalesce(Sum('amount_spent'), 0.0, output_field=FloatField())
        )
        alloc_val = float(c_fin['alloc'] or 0)
        spent_val = float(c_fin['spent'] or 0)
        total_regional_capital += alloc_val
        rate = round((c_comp / c_tot) * 100, 1)
        util = round((spent_val / alloc_val * 100), 1) if alloc_val > 0 else 0.0
        iss_count = ReportIssue.objects.filter(project__in=reg_projects).count()

        all_regions_summary.append({
            'region': reg,
            'total': c_tot,
            'completed': c_comp,
            'ongoing': reg_projects.filter(project_status='ongoing').count(),
            'delayed': c_del,
            'completion_rate': rate,
            'allocated': alloc_val,
            'spent': spent_val,
            'utilization': util,
            'issues_count': iss_count,
        })

    all_regions_summary.sort(key=lambda x: (x['completion_rate'], x['allocated']), reverse=True)

    context = {
        "regions": regions,
        "region1": region1,
        "region2": region2,
        "data1": data1,
        "data2": data2,
        "national_data": national_data,
        "all_regions_summary": all_regions_summary,
        "total_tracked_regions": len(regions),
        "total_regional_capital": total_regional_capital,
    }

    return render(request, "regional_analytics/regional_analysis.html", context)

def generate_announcements():

    projects = Project.objects.all()

    # 1. Delayed Projects
    delayed = projects.filter(project_status='delayed')
    if delayed.count() > 0:
        Announcement.objects.create(
            title="Delayed Projects Alert",
            message=f"{delayed.count()} projects are currently delayed. Immediate attention required.",
            level="warning"
        )

    # 2. Completed Projects
    completed = projects.filter(project_status='completed')
    if completed.count() > 0:
        Announcement.objects.create(
            title="Project Completion Update",
            message=f"{completed.count()} projects have been successfully completed.",
            level="info"
        )

    # 3. Budget Anomalies
    for p in projects:
        if p.amount_spent and p.project_Budgeting:
            if p.amount_spent > p.project_Budgeting * 1.5:
                Announcement.objects.create(
                    title=f"Budget Overrun: {p.project_title}",
                    message="Project exceeded budget by more than 50%.",
                    level="critical"
                )

    # 4. Stalled Projects (no update in 30 days)
    for p in projects:
        if p.updated_at:
            days = (timezone.now() - p.updated_at).days
            if days > 30:
                Announcement.objects.create(
                    title=f"Stalled Project: {p.project_title}",
                    message=f"No updates for {days} days.",
                    level="warning"
                )



def announcements(request):
    announcements = Announcement.objects.all().order_by('-created_at')
    return render(request, 'announcements/list.html', {
        'announcements': announcements
    })


@login_required(login_url='login')
def citizen_portal(request):
    submissions = CitizenSubmission.objects.filter(user=request.user).order_by('-created_at')
    proje = Project.objects.all()

    # Stats for the citizen dashboard
    total_submissions = submissions.count()
    pending_count = submissions.filter(status='pending').count()
    reviewed_count = submissions.filter(status='reviewed').count()
    approved_count = submissions.filter(status='approved').count()
    rejected_count = submissions.filter(status='rejected').count()
    resolved_count = submissions.filter(status='resolved').count()

    # Category breakdown
    suggestions = submissions.filter(category='suggestion').count()
    complaints = submissions.filter(category='complaint').count()
    reports = submissions.filter(category='report').count()
    commendations = submissions.filter(category='commendation').count()

    # Recent activity
    recent_submissions = submissions[:5]

    # Public projects for participation
    public_projects = Project.objects.filter(is_public=True).order_by('-created_at')[:6]

    # Active participations
    participations = Participation.objects.filter(user=request.user).order_by('-joined_at')[:5]
    total_participations = Participation.objects.filter(user=request.user).count()

    # Evidence submitted by user
    evidence = CitizenEvidence.objects.filter(user=request.user).order_by('-created_at')
    total_evidence = evidence.count()
    verified_evidence = evidence.filter(status='verified').count()

    # Announcements
    announcements = Announcement.objects.all().order_by('-created_at')[:5]

    return render(request, 'public_participation/citizen.html', {
        'submissions': submissions,
        'proje': proje,
        'total_submissions': total_submissions,
        'pending_count': pending_count,
        'reviewed_count': reviewed_count,
        'approved_count': approved_count,
        'rejected_count': rejected_count,
        'resolved_count': resolved_count,
        'suggestions': suggestions,
        'complaints': complaints,
        'reports': reports,
        'commendations': commendations,
        'recent_submissions': recent_submissions,
        'public_projects': public_projects,
        'participations': participations,
        'total_participations': total_participations,
        'evidence': evidence,
        'total_evidence': total_evidence,
        'verified_evidence': verified_evidence,
        'announcements': announcements,
    })

@login_required(login_url='login')
def submit_issue(request):
    if request.method == "POST":

        title = request.POST.get('title')
        message = request.POST.get('message')
        category = request.POST.get('category')
        project_id = request.POST.get('project')

        if not title or not message:
            messages.error(request, "Please provide both a title and message.")
            return redirect('citizen_portal')

        submission = CitizenSubmission.objects.create(
            user=request.user,
            title=title,
            message=message,
            category=category or 'suggestion',
            project_id=project_id if project_id else None
        )
        audit(request, 'citizen_submission', submission, changes={'title': title, 'category': category})
        messages.success(request, "Your submission has been received successfully! An official will review it soon.")

        return redirect('citizen_portal')



@login_required(login_url='login')
def contractor_detail(request, pk):
    """Full detail page for a single registered contractor: profile, assigned
    projects, awarded tenders, stage reports, ratings and compliance documents."""
    is_contractor_role = getattr(request.user, 'role', None) == 'contractor'
    contractor = get_object_or_404(
        Contractor.objects.prefetch_related('projects', 'awarded_tenders',
                                            'contractorrating_set__project',
                                            'contractorrating_set__rated_by',
                                            'documents'),
        id=pk
    )

    projects = contractor.projects.all()
    can_rate_contractor = has_role(request.user, OFFICER_ROLES)
    rating_form = ContractorRatingForm(projects=projects)
    if request.method == 'POST':
        if not can_rate_contractor:
            return HttpResponseForbidden("Only authorized officers can rate contractors.")
        if request.POST.get('action') != 'save_rating':
            return HttpResponseBadRequest('Unsupported contractor profile action.')

        rating_form = ContractorRatingForm(request.POST, projects=projects)
        if rating_form.is_valid():
            project = rating_form.cleaned_data['project']
            rating = ContractorRating.objects.filter(
                contractor=contractor,
                project=project,
                rated_by=request.user,
            ).order_by('-created_at').first()
            if rating is None:
                rating = ContractorRating(
                    contractor=contractor,
                    project=project,
                    rated_by=request.user,
                )
            rating.quality_score = rating_form.cleaned_data['quality_score']
            rating.speed_score = rating_form.cleaned_data['speed_score']
            rating.compliance_score = rating_form.cleaned_data['compliance_score']
            rating.comment = rating_form.cleaned_data['comment']
            rating.save()
            audit(
                request,
                'contractor_rated',
                rating,
                project=project,
                changes={'average_score': rating.average_score()},
            )
            messages.success(request, 'Contractor performance rating saved.')
            return redirect('contractor_detail', pk=contractor.pk)

    awarded_tenders = contractor.awarded_tenders.select_related('project').all()
    ratings = contractor.contractorrating_set.select_related('project', 'rated_by').order_by('-created_at')
    documents = contractor.documents.order_by('-uploaded_at')
    can_award_tenders = has_role(request.user, TENDER_AWARD_ROLES)
    pending_tender_applications = TenderApplication.objects.none()
    if can_award_tenders:
        application_identity = Q()
        if contractor.company:
            application_identity |= Q(company_name__iexact=contractor.company)
        if contractor.email:
            application_identity |= Q(company_email__iexact=contractor.email)
        if application_identity:
            pending_tender_applications = TenderApplication.objects.filter(
                application_identity,
                status__in=['submitted', 'under_review', 'shortlisted'],
                tender__status__in=['published', 'closed', 'evaluating'],
            ).select_related('tender', 'tender__project').order_by(
                '-submitted_at'
            )

    reports = StageReport.objects.none()
    if is_contractor_role:
        reports = StageReport.objects.filter(
            Q(contractor=contractor) |
            Q(project__in=projects, contractor__isnull=True)
        ).select_related('project', 'stage', 'reported_by').order_by('-created_at')

    # Simple stats for the header cards
    total_projects = projects.count()
    completed_projects = projects.filter(project_status='completed').count()
    delayed_projects = projects.filter(project_status='delayed').count()
    ongoing_projects = projects.filter(project_status='ongoing').count()
    total_awarded = sum(float(t.award_amount or t.estimated_budget or 0) for t in awarded_tenders)

    return render(request, 'contractors/detail.html', {
        'contractor': contractor,
        'projects': projects,
        'awarded_tenders': awarded_tenders,
        'ratings': ratings,
        'documents': documents,
        'reports': reports,
        'is_contractor_role': is_contractor_role,
        'can_rate_contractor': can_rate_contractor,
        'rating_form': rating_form,
        'can_award_tenders': can_award_tenders,
        'pending_tender_applications': pending_tender_applications,
        'can_upload_contractor_documents': (
            is_contractor_role
            and _contractors_for_user(request.user).filter(pk=contractor.pk).exists()
        ),
        'total_projects': total_projects,
        'completed_projects': completed_projects,
        'delayed_projects': delayed_projects,
        'ongoing_projects': ongoing_projects,
        'total_awarded': total_awarded,
    })


@login_required(login_url='login')
def contractor_dashboard(request):
    is_contractor_role = getattr(request.user, 'role', '') in PROJECT_WORKER_ROLES
    con, detected_from_contractor = _detect_projects_for_user(request.user)
    contractors = Contractor.objects.none() if is_contractor_role else list(
        Contractor.objects.all().prefetch_related('projects', 'awarded_tenders').order_by('-created_at')
    )
    contractor_email_counts = {}
    for contractor_item in contractors:
        normalized_email = (contractor_item.email or '').strip().casefold()
        if normalized_email:
            contractor_email_counts[normalized_email] = contractor_email_counts.get(normalized_email, 0) + 1
    for contractor_item in contractors:
        normalized_email = (contractor_item.email or '').strip().casefold()
        contractor_item.possible_duplicate = bool(
            normalized_email and contractor_email_counts.get(normalized_email, 0) > 1
        )
    reports = StageReport.objects.select_related(
        'project', 'stage', 'contractor', 'reported_by', 'reviewed_by'
    ).all().order_by('-created_at')
    stages = ProjectStage.objects.select_related('project').all()
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not (request.user.is_superuser or request.user.role in OFFICER_ROLES):
        return HttpResponseForbidden("You can view contractor performance, but you cannot create, update, or delete contractor records.")

    context = {
        'contractors': contractors,
        'reports': reports,
        'con': con,
        'stages': stages,
        'contractor_display_name': request.user.full_name,
        'is_contractor_role': is_contractor_role,
        'is_business_contractor': request.user.role == 'contractor',
        'detected_from_contractor': detected_from_contractor,
        'can_review_contractor_submissions': request.user.is_superuser or request.user.role in OFFICER_ROLES,
        'can_delete_contractors': request.user.is_superuser or request.user.role in CONTRACTOR_DELETE_ROLES,
    }

    if is_contractor_role:
        projects = con.select_related('district', 'category').prefetch_related(
            'stages', 'milestones', 'documents', 'evidences'
        )
        for project_item in projects:
            project_stages = list(project_item.stages.all())
            project_item.dashboard_progress = round(
                sum(float(stage.progress_percentage or 0) for stage in project_stages) / len(project_stages)
            ) if project_stages else 0

        project_ids = projects.values_list('id', flat=True)
        reports = reports.filter(project_id__in=project_ids, reported_by=request.user).prefetch_related(
            'images', 'attachments'
        )
        payment_requests = ContractorPaymentRequest.objects.filter(
            project_id__in=project_ids, submitted_by=request.user
        ).select_related('project', 'reviewed_by')
        milestones = Milestone.objects.filter(project_id__in=project_ids).select_related(
            'project', 'stage'
        ).order_by('due_date')

        contractor_records = _contractors_for_user(request.user)
        awarded_tender_applications = TenderApplication.objects.filter(
            applicant=request.user,
            status='awarded',
            tender__status='awarded',
        ).select_related('tender', 'tender__project', 'tender__awarded_to').order_by(
            '-tender__award_date', '-submitted_at'
        )
        open_tenders = Tender.objects.filter(
            status__in=['published', 'open'],
        ).filter(
            Q(closing_date__isnull=True) | Q(closing_date__gte=django_timezone.localdate())
        ).exclude(
            applications__applicant=request.user,
        ).select_related('project').order_by('closing_date', '-created_at')[:8]

        context.update({
            'con': projects,
            'reports': reports,
            'stages': ProjectStage.objects.filter(project_id__in=project_ids).select_related('project'),
            'milestones': milestones,
            'overdue_milestones': milestones.filter(due_date__lt=timezone.localdate()).exclude(status='completed'),
            'payment_requests': payment_requests,
            'pending_report_count': reports.filter(review_status='pending').count(),
            'pending_payment_count': payment_requests.filter(status='pending').count(),
            'ongoing_project_count': projects.filter(project_status='ongoing').count(),
            'completed_project_count': projects.filter(project_status='completed').count(),
            'delayed_project_count': projects.filter(
                Q(project_status='delayed') |
                (Q(end_date__lt=timezone.localdate()) & ~Q(project_status__in=['completed', 'cancelled']))
            ).distinct().count(),
            'contractor_record': contractor_records.first(),
            'awarded_tender_applications': awarded_tender_applications,
            'open_tenders': open_tenders,
            'contractor_documents': ContractorDocument.objects.filter(
                contractor__in=contractor_records
            ).order_by('-uploaded_at'),
            'performance_ratings': ContractorRating.objects.filter(
                contractor__in=contractor_records, project_id__in=project_ids
            ).select_related('project', 'rated_by').order_by('-created_at'),
            'open_project_issues': ReportIssue.objects.filter(
                project_id__in=project_ids
            ).exclude(status__in=['resolved', 'dismissed']).select_related('project').order_by('-created_at')[:10],
            'project_documents': ProjectDocument.objects.filter(
                project_id__in=project_ids
            ).select_related('project').order_by('-uploaded_at')[:10],
            'contractor_notifications': Notification.objects.filter(
                user=request.user
            ).order_by('-created_at')[:6],
            'total_project_count': projects.count(),
            'contract_total': projects.aggregate(total=Sum('project_Budgeting'))['total'] or 0,
            'awarded_contract_value': Tender.objects.filter(
                awarded_to__in=contractor_records, project_id__in=project_ids
            ).aggregate(total=Sum('award_amount'))['total'] or 0,
            'outstanding_payment_total': payment_requests.filter(
                status__in=['approved', 'pending']
            ).aggregate(total=Sum('amount'))['total'] or 0,
        })
    else:
        context['reports'] = reports

    return render(request, 'contractors/dashboard.html', context)


@login_required(login_url='login')
@require_POST
def delete_contractor(request, pk):
    if not has_role(request.user, CONTRACTOR_DELETE_ROLES):
        return HttpResponseForbidden("Only an admin or government official can delete contractor records.")
    contractor = get_object_or_404(Contractor, pk=pk)
    contractor_label = contractor.company or contractor.name or f'Contractor #{contractor.pk}'
    with transaction.atomic():
        linked_accounts = User.objects.filter(role='contractor', email__iexact=contractor.email) if contractor.email else User.objects.none()
        if contractor.company:
            linked_accounts = linked_accounts.filter(organization__iexact=contractor.company)
        for linked_account in linked_accounts:
            audit(request, 'contractor_login_revoked', linked_account, changes={
                'contractor': contractor_label,
                'reason': 'contractor_profile_deleted',
            })
            linked_account.is_active = False
            linked_account.save(update_fields=['is_active'])
        audit(request, 'contractor_deleted', contractor, changes={
            'company': contractor.company,
            'name': contractor.name,
            'email': contractor.email,
        })
        contractor.delete()
    messages.success(request, f'Contractor record for {contractor_label} was deleted.')
    return redirect('contractor_performance')


@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def register_contractor(request):
    form = ProfessionalAccountRegistrationForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        data = form.cleaned_data
        role = data['role']
        company = data.get('company', '').strip()
        email = data['email']
        if role == 'contractor':
            blacklisted = Contractor.objects.filter(is_blacklisted=True).filter(
                Q(email__iexact=email) | Q(company__iexact=company)
            ).first()
            if blacklisted:
                audit(
                    request,
                    'contractor_registration_blocked_blacklist',
                    blacklisted,
                    changes={'company': blacklisted.company},
                )
                messages.error(
                    request,
                    f"Registration blocked: '{blacklisted.company or blacklisted.name}' is blacklisted."
                )
                return redirect('contractor_performance')

            existing_profiles = Contractor.objects.filter(email__iexact=email)
            if existing_profiles.exists():
                matching_company_profiles = existing_profiles.filter(company__iexact=company)
                if matching_company_profiles.count() != 1:
                    form.add_error(
                        'company',
                        'This email is already listed under a different or duplicate contractor profile. '
                        'Resolve the existing registry entry before creating this account.',
                    )
                    return render(request, 'contractors/register.html', {'form': form})
                existing_contractor = matching_company_profiles.first()
            else:
                existing_contractor = None

        username_base = ''.join(
            character for character in email.split('@', 1)[0].lower()
            if character.isalnum()
        )[:12] or 'account'
        username = username_base
        while User.objects.filter(username__iexact=username).exists():
            username = f"{username_base[:13]}{get_random_string(6).lower()}"[:20]

        user = User(
            username=username,
            email=email,
            name=data['name'],
            role=role,
            phone_number=data.get('phone', ''),
            organization=company if role == 'contractor' else data.get('organization', ''),
            profile=data.get('profile') or 'avatar.png',
            is_enduser=False,
        )
        user.set_password(data['password1'])
        with transaction.atomic():
            user.save()
            if role == 'contractor':
                if existing_contractor:
                    contractor = existing_contractor
                    audit(request, 'contractor_account_linked', contractor, changes={'account_email': email})
                else:
                    contractor = Contractor.objects.create(
                        name=data['name'],
                        company=company,
                        phone=data.get('phone', ''),
                        email=email,
                        location=data['location'],
                        registration_no=data['registration_no'],
                        category=data['category'],
                        profile=data['profile'],
                    )
                    audit(request, 'created', contractor, changes={'company': company})
            audit(request, 'professional_account_created', user, changes={'role': role})

        role_label = user.get_role_display()
        messages.success(
            request,
            f'{role_label} account created for {user.email}. Give the account holder the password directly.',
        )
        return redirect('contractor_performance')
    return render(request, 'contractors/register.html', {'form': form})


def _detect_projects_for_user(user):
    """Return projects a contractor is assigned to, or a user's own project activity."""
    if getattr(user, 'role', '') in PROJECT_WORKER_ROLES:
        return assigned_projects(user), True

    project_ids = set()
    # Tenders this user applied for (awarded first) -> the tender's project
    app_projects = TenderApplication.objects.filter(applicant=user).order_by(
        'status'
    ).values_list('tender__project_id', flat=True)
    project_ids.update(pid for pid in app_projects if pid)
    # Projects the user participates in
    project_ids.update(Participation.objects.filter(user=user).values_list('project_id', flat=True))
    # Projects the user created
    project_ids.update(Project.objects.filter(created_by=user).values_list('id', flat=True))
    # Projects the user already reported on
    project_ids.update(StageReport.objects.filter(reported_by=user).values_list('project_id', flat=True))

    projects = Project.objects.filter(id__in=[pid for pid in project_ids if pid])
    return projects, False


@login_required(login_url='login')
def submit_stage_report(request):
    if getattr(request.user, 'role', None) not in PROJECT_WORKER_ROLES:
        return HttpResponseForbidden("Only project delivery professionals can submit stage reports.")

    projects, detected_from_contractor = _detect_projects_for_user(request.user)

    # Contractor identity = the current logged-in user (via their role).
    # A StageReport.contractor link is only set if a Contractor record already
    # happens to match the user — none is ever created or required.
    my_contractor = _contractors_for_user(request.user).first()

    if request.method == "POST":
        project_id = request.POST.get('project')
        if not projects.filter(pk=project_id).exists():
            messages.error(request, "You can only submit a stage report for a project assigned to you.")
            return redirect('contractor_performance')

        status_project = projects.get(pk=project_id)
        reported_status = (request.POST.get('project_status') or '').strip()
        allowed_statuses = {'ongoing', 'delayed', 'stalled', 'suspended'}
        if reported_status and reported_status not in allowed_statuses:
            messages.error(request, "Choose a valid project status.")
            return redirect(f"{reverse('contractor_project_works', args=[project_id])}?tab=reports")

        try:
            uploads = list(request.FILES.getlist('photos')) + list(request.FILES.getlist('attachments'))
            if request.FILES.get('photo'):
                uploads.append(request.FILES['photo'])
            if request.FILES.get('supporting_document'):
                uploads.append(request.FILES['supporting_document'])
            allowed_extensions = {
                '.pdf', '.jpg', '.jpeg', '.png', '.gif', '.webp', '.mp4',
                '.mov', '.avi', '.mkv', '.webm', '.doc', '.docx', '.xls', '.xlsx',
            }
            for upload in uploads:
                extension = '.' + upload.name.rsplit('.', 1)[-1].lower() if '.' in upload.name else ''
                if extension not in allowed_extensions:
                    raise ValidationError(f"Unsupported attachment type: {upload.name}")
                if upload.size > 20 * 1024 * 1024:
                    raise ValidationError(f"Attachment {upload.name} exceeds the 20 MB limit.")

            image_field = StageReportImage._meta.get_field('image')
            for image_file in request.FILES.getlist('photos'):
                image_field.clean(image_file, None)

            progress_val = request.POST.get('progress') or request.POST.get('progress_percentage') or 0
            # Contractors describe the actual phase/work package in free text.
            stage_description = (request.POST.get('stage_description') or request.POST.get('stage') or '').strip()
            matched_stage = None
            project_id = request.POST.get('project')
            if stage_description and project_id:
                # Keep the relational link only when their free-text entry
                # exactly matches a tracked stage; otherwise save it as entered.
                matched_stage = ProjectStage.objects.filter(
                    project_id=project_id,
                    stage_name__iexact=stage_description,
                ).first()
            if matched_stage and not stage_description:
                stage_description = matched_stage.stage_name
            report = StageReport(
                project_id=project_id,
                stage=matched_stage,
                stage_description=stage_description or None,
                contractor=my_contractor,
                reported_by=request.user,
                description=request.POST.get('description'), progress_percentage=progress_val,
                location=request.POST.get('location'), photo=request.FILES.get('photo'),
                delay_reason=request.POST.get('delay_reason', '').strip(),
                corrective_actions=request.POST.get('corrective_actions', '').strip(),
                supporting_document=request.FILES.get('supporting_document'),
            )
            report.full_clean()
            report.save()
            if reported_status and reported_status != status_project.project_status:
                old_status = status_project.project_status
                apply_status_change(
                    status_project, reported_status, actor=request.user, source='assignee'
                )
                status_project.status_history.filter(
                    changed_by=request.user,
                    from_status=old_status,
                    to_status=reported_status,
                ).order_by('-changed_at').update(note=report.description[:255])
            # Extra verification photos (multiple images allowed)
            for image_file in request.FILES.getlist('photos'):
                StageReportImage.objects.create(report=report, image=image_file)
            for attachment in request.FILES.getlist('attachments'):
                StageReportAttachment.objects.create(report=report, file=attachment)
            audit(request, 'stage_report_submitted', report, project=report.project)
            messages.success(request, "Stage report submitted successfully.")
        except (ValueError, ValidationError) as error:
            messages.error(request, f'Unable to submit report: {error}')
            if projects.filter(pk=project_id).exists():
                return redirect(
                    f"{reverse('contractor_project_works', args=[project_id])}?tab=reports"
                )
            return redirect('contractor_performance')
        return redirect(
            f"{reverse('contractor_project_works', args=[report.project_id])}?tab=reports"
        )

    # If the current user's role is 'contractor', the projects come from their own
    # assignments. Single = locked; multiple = choose unless the project was
    # supplied by a project-specific report link.
    preselected_project = None
    requested_project_id = request.GET.get('project')
    if requested_project_id:
        try:
            preselected_project = projects.filter(pk=requested_project_id).first()
        except (TypeError, ValueError):
            preselected_project = None
    if preselected_project is None and projects.count() == 1:
        preselected_project = projects.first()

    return render(request, 'contractors/report_form.html', {
        'projects': projects,
        'preselected_project': preselected_project,
        'project_details_url': (
            reverse('contractor_project_works', args=[preselected_project.id])
            if preselected_project
            else None
        ),
        'contractor_display_name': request.user.full_name,
        'is_contractor_role': request.user.role in PROJECT_WORKER_ROLES,
        'project_status_choices': [
            ('ongoing', 'Ongoing'),
            ('delayed', 'Delayed'),
            ('stalled', 'Stalled'),
            ('suspended', 'Suspended'),
        ],
        'detected_from_contractor': detected_from_contractor,
    })


@login_required(login_url='login')
def contractor_profile_settings(request):
    if request.user.role != 'contractor':
        return HttpResponseForbidden("Only contractor accounts can manage contractor profile details.")

    contractor = _contractors_for_user(request.user).first()
    if contractor is None:
        contractor = Contractor(email=request.user.email, name=request.user.full_name)
    form = ContractorProfileForm(
        request.POST or None,
        request.FILES or None,
        instance=contractor,
        contact_email=request.user.email,
        user=request.user,
    )
    if request.method == 'POST' and form.is_valid():
        contractor = form.save(commit=False)
        contractor.email = request.user.email
        contractor.save()
        request.user.organization = contractor.company
        request.user.name = form.cleaned_data['personal_name'].strip()
        request.user.phone_number = form.cleaned_data['personal_phone'].strip()
        request.user.location = contractor.location
        request.user.save(update_fields=['name', 'organization', 'phone_number', 'location', 'updated'])
        messages.success(request, 'Your personal and company details were updated.')
        return redirect('contractor_performance')

    return render(request, 'contractors/profile_settings.html', {'form': form})


@login_required(login_url='login')
def contractor_document_upload(request):
    if request.user.role != 'contractor':
        return HttpResponseForbidden("Only contractor accounts can upload compliance documents.")
    user_contractors = _contractors_for_user(request.user)
    contractor_id = request.POST.get('contractor') or request.GET.get('contractor')
    if contractor_id:
        contractor = get_object_or_404(user_contractors, pk=contractor_id)
    else:
        contractor = user_contractors.first()
    if contractor is None:
        messages.error(request, 'Save your contractor profile before uploading compliance documents.')
        return redirect('contractor_profile_settings')

    next_url = request.POST.get('next') or request.GET.get('next', '')
    if not url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        next_url = ''

    form = ContractorDocumentForm(request.POST or None, request.FILES or None)
    if request.method == 'POST' and form.is_valid():
        document = form.save(commit=False)
        document.contractor = contractor
        document.save()
        messages.success(request, 'Compliance document uploaded.')
        return redirect(next_url or 'contractor_performance')
    return render(request, 'contractors/document_upload.html', {
        'form': form,
        'next_url': next_url,
        'contractor_id': contractor.pk,
    })


@login_required(login_url='login')
def contractor_payment_request(request):
    if request.user.role not in PROJECT_WORKER_ROLES:
        return HttpResponseForbidden("Only project delivery professionals can submit payment requests.")

    projects, _detected = _detect_projects_for_user(request.user)
    form = ContractorPaymentRequestForm(
        request.POST or None,
        request.FILES or None,
        project_queryset=projects,
    )
    if request.method == 'POST':
        if form.is_valid():
            payment_request = form.save(commit=False)
            if not project_worker_assigned_to_project(request.user, payment_request.project):
                return HttpResponseForbidden("You can only submit payment requests for projects assigned to you.")
            payment_request.submitted_by = request.user
            payment_request.contractor = _contractors_for_user(request.user).first()
            payment_request.save()
            audit(
                request,
                'contractor_payment_request_submitted',
                payment_request,
                project=payment_request.project,
            )
            messages.success(request, 'Invoice and payment request submitted for review.')
            return redirect('contractor_performance')
        messages.error(request, 'Please correct the highlighted fields and submit the invoice again.')

    return render(request, 'contractors/payment_request_form.html', {
        'form': form,
        'projects': projects,
    })


@login_required(login_url='login')
def contractor_export(request):
    if request.user.role not in PROJECT_WORKER_ROLES:
        return HttpResponseForbidden("Only project delivery professionals can export assigned project records.")

    projects, _detected = _detect_projects_for_user(request.user)
    project_ids = projects.values_list('id', flat=True)
    workbook = Workbook()
    project_sheet = workbook.active
    project_sheet.title = 'Projects'
    project_sheet.append(['Project', 'Status', 'Location', 'Budget', 'Start date', 'Deadline'])
    for project in projects:
        project_sheet.append([
            project.project_title,
            project.get_project_status_display(),
            project.project_location,
            float(project.project_Budgeting or 0),
            project.start_date.isoformat() if project.start_date else '',
            project.end_date.isoformat() if project.end_date else '',
        ])

    milestone_sheet = workbook.create_sheet('Milestones')
    milestone_sheet.append(['Project', 'Milestone', 'Status', 'Progress %', 'Due date'])
    for milestone in Milestone.objects.filter(project_id__in=project_ids).select_related('project'):
        milestone_sheet.append([
            milestone.project.project_title,
            milestone.title,
            milestone.get_status_display(),
            milestone.progress_percentage,
            milestone.due_date.isoformat() if milestone.due_date else '',
        ])

    report_sheet = workbook.create_sheet('Progress reports')
    report_sheet.append(['Project', 'Stage', 'Progress %', 'Review status', 'Submitted', 'Reviewer comments'])
    for report in StageReport.objects.filter(
        project_id__in=project_ids, reported_by=request.user
    ).select_related('project', 'stage'):
        report_sheet.append([
            report.project.project_title,
            report.stage.stage_name if report.stage_id else report.stage_description,
            report.progress_percentage,
            report.get_review_status_display(),
            report.created_at.strftime('%Y-%m-%d %H:%M'),
            report.reviewer_comments,
        ])

    payment_sheet = workbook.create_sheet('Invoices and payments')
    payment_sheet.append(['Project', 'Invoice number', 'Description', 'Amount', 'Status', 'Submitted', 'Reviewer comments'])
    for payment in ContractorPaymentRequest.objects.filter(
        project_id__in=project_ids, submitted_by=request.user
    ).select_related('project'):
        payment_sheet.append([
            payment.project.project_title,
            payment.invoice_number,
            payment.title,
            float(payment.amount),
            payment.get_status_display(),
            payment.created_at.strftime('%Y-%m-%d %H:%M'),
            payment.reviewer_comments,
        ])

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename="contractor-project-records.xlsx"'
    workbook.save(response)
    return response


@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def contractor_review_queue(request):
    if request.method == 'POST':
        submission_type = request.POST.get('submission_type')
        submission_id = request.POST.get('submission_id', '')
        action = request.POST.get('action')
        comments = request.POST.get('reviewer_comments', '').strip()
        if not submission_id.isdigit():
            messages.error(request, 'The selected submission could not be found.')
            return redirect('contractor_review_queue')

        if submission_type == 'report' and action in {'approved', 'rejected'}:
            submission = get_object_or_404(
                StageReport.objects.select_related('project', 'reported_by'),
                pk=int(submission_id),
                review_status='pending',
            )
            if action == 'rejected' and not comments:
                messages.error(request, 'Add a reviewer comment when rejecting a progress report.')
                return redirect('contractor_review_queue')
            submission.review_status = action
            submission.reviewer_comments = comments
            submission.reviewed_by = request.user
            submission.reviewed_at = timezone.now()
            submission.save(update_fields=[
                'review_status', 'reviewer_comments', 'reviewed_by', 'reviewed_at',
            ])
            audit(request, f'stage_report_{action}', submission, project=submission.project)
            if submission.reported_by:
                notify(
                    submission.reported_by,
                    'update',
                    f'Progress report {action}',
                    f'Your report for {submission.project.project_title} was {action}.',
                    link=reverse('contractor_performance'),
                )
            messages.success(request, f'Progress report {action}.')
        elif submission_type == 'payment' and action in {'approved', 'rejected', 'paid', 'mpesa'}:
            submission = get_object_or_404(
                ContractorPaymentRequest.objects.select_related('project', 'submitted_by', 'contractor'),
                pk=int(submission_id),
            )
            if action == 'paid' and submission.status != 'approved':
                messages.error(request, 'Only approved payment requests can be marked paid.')
                return redirect('contractor_review_queue')
            if action == 'paid' and submission.disbursement_status in {'pending', 'successful'}:
                messages.error(request, 'This payment is already being processed through M-Pesa.')
                return redirect('contractor_review_queue')
            if action in {'approved', 'rejected'} and submission.status != 'pending':
                messages.error(request, 'This payment request has already been reviewed.')
                return redirect('contractor_review_queue')
            if action == 'mpesa':
                if submission.status != 'approved':
                    messages.error(request, 'Only approved payment requests can be sent through M-Pesa.')
                    return redirect('contractor_review_queue')
                if submission.disbursement_status in {'pending', 'successful'}:
                    messages.error(request, 'This payment is already being processed through M-Pesa.')
                    return redirect('contractor_review_queue')
                if not submission.contractor or not submission.contractor.phone:
                    messages.error(request, 'Add a valid M-Pesa phone number to the contractor profile first.')
                    return redirect('contractor_review_queue')
                try:
                    phone_number = normalize_kenyan_phone(submission.contractor.phone)
                except ValueError as exc:
                    messages.error(request, str(exc))
                    return redirect('contractor_review_queue')
                if submission.amount != submission.amount.to_integral_value():
                    messages.error(request, 'M-Pesa B2C payments must be a whole number of Kenyan shillings.')
                    return redirect('contractor_review_queue')
                try:
                    access_token = get_access_token()
                except DarajaError as exc:
                    messages.error(request, str(exc))
                    return redirect('contractor_review_queue')

                with transaction.atomic():
                    submission = ContractorPaymentRequest.objects.select_for_update().get(pk=submission.pk)
                    if submission.status != 'approved':
                        messages.error(request, 'Only approved payment requests can be sent through M-Pesa.')
                        return redirect('contractor_review_queue')
                    if submission.disbursement_status in {'pending', 'successful'}:
                        messages.error(request, 'This payment is already being processed through M-Pesa.')
                        return redirect('contractor_review_queue')
                    submission.disbursement_status = 'pending'
                    submission.mpesa_phone_number = phone_number
                    submission.mpesa_conversation_id = ''
                    submission.mpesa_originator_conversation_id = ''
                    submission.mpesa_result_code = None
                    submission.mpesa_result_description = 'Payout request submitted; awaiting Safaricom confirmation.'
                    submission.save(update_fields=[
                        'disbursement_status', 'mpesa_phone_number',
                        'mpesa_conversation_id', 'mpesa_originator_conversation_id',
                        'mpesa_result_code', 'mpesa_result_description', 'updated_at',
                    ])
                audit(
                    request,
                    'mpesa_payment_initiated',
                    submission,
                    project=submission.project,
                    changes={'amount': str(submission.amount), 'phone_last_four': phone_number[-4:]},
                )
                try:
                    result = submit_b2c_payment(submission, phone_number, access_token)
                except DarajaRejected as exc:
                    ContractorPaymentRequest.objects.filter(
                        pk=submission.pk,
                        disbursement_status='pending',
                    ).update(
                        disbursement_status='failed',
                        mpesa_result_description=str(exc),
                    )
                    audit(
                        request,
                        'mpesa_payment_rejected',
                        submission,
                        project=submission.project,
                        changes={'result': str(exc)},
                    )
                    messages.error(request, f'M-Pesa rejected the payout: {exc}')
                    return redirect('contractor_review_queue')
                except DarajaError as exc:
                    ContractorPaymentRequest.objects.filter(
                        pk=submission.pk,
                        disbursement_status='pending',
                    ).update(mpesa_result_description=str(exc))
                    logger.error('M-Pesa payout %s has an unknown outcome: %s', submission.pk, exc)
                    messages.warning(
                        request,
                        'Safaricom has not confirmed the payout request. It remains pending; '
                        'check its Daraja status before attempting another payment.',
                    )
                    return redirect('contractor_review_queue')

                ContractorPaymentRequest.objects.filter(
                    pk=submission.pk,
                    disbursement_status='pending',
                ).update(
                    mpesa_conversation_id=result['ConversationID'],
                    mpesa_originator_conversation_id=result['OriginatorConversationID'],
                    mpesa_result_description=result.get('ResponseDescription', ''),
                )
                submission.refresh_from_db()
                _apply_mpesa_callbacks(submission)

                # Notify the contractor by SMS that the payout has been sent to
                # Safaricom, and record the message in the audit trail.
                try:
                    send_payment_sms(
                        submission,
                        (
                            f"GovTracker payment: KES {submission.amount:,.2f} "
                            f"for '{submission.title}' on project "
                            f"{submission.project.project_title} has been sent "
                            f"to your M-Pesa. Reference: {submission.mpesa_conversation_id or submission.pk}."
                        ),
                        purpose="payout-initiated",
                        actor=request.user,
                        request=request,
                    )
                    messages.success(
                        request,
                        'Payout request sent to Safaricom and the contractor was '
                        'notified by SMS. Awaiting M-Pesa confirmation.'
                    )
                except PaymentSmsError as exc:
                    messages.warning(
                        request,
                        'Payout request sent to Safaricom, but the contractor SMS '
                        f'could not be sent: {exc}'
                    )
                return redirect('contractor_review_queue')

            if action == 'rejected' and not comments:
                messages.error(request, 'Add a reviewer comment when rejecting a payment request.')
                return redirect('contractor_review_queue')
            disbursement_reference = request.POST.get('disbursement_reference', '').strip()
            if action == 'paid' and not disbursement_reference:
                messages.error(request, 'Enter the government payment or transfer reference before marking paid.')
                return redirect('contractor_review_queue')
            submission.status = action
            update_fields = ['status', 'updated_at']
            if action == 'paid':
                submission.paid_at = timezone.now()
                submission.paid_by = request.user
                submission.disbursement_reference = disbursement_reference
                update_fields.extend(['paid_at', 'paid_by', 'disbursement_reference'])
            else:
                submission.reviewer_comments = comments
                submission.reviewed_by = request.user
                submission.reviewed_at = timezone.now()
                update_fields.extend(['reviewer_comments', 'reviewed_by', 'reviewed_at'])
            submission.save(update_fields=update_fields)
            audit(request, f'contractor_payment_{action}', submission, project=submission.project)

            # When an external transfer is recorded, notify the contractor by SMS
            # and keep the message in the audit trail.
            if action == 'paid':
                try:
                    send_payment_sms(
                        submission,
                        (
                            f"GovTracker payment: KES {submission.amount:,.2f} for "
                            f"'{submission.title}' on project "
                            f"{submission.project.project_title} has been paid via "
                            f"government transfer. Reference: {submission.disbursement_reference}."
                        ),
                        purpose="external-transfer-paid",
                        actor=request.user,
                        request=request,
                    )
                except PaymentSmsError as exc:
                    messages.warning(
                        request,
                        f'Payment recorded, but the contractor SMS could not be '
                        f'sent: {exc}'
                    )

            # Notify the contractor when a payment request is rejected so they
            # can correct the invoice and resubmit.
            if action == 'rejected':
                try:
                    send_payment_sms(
                        submission,
                        (
                            f"GovTracker payment update: your invoice "
                            f"'{submission.title}' (KES {submission.amount:,.2f}) "
                            f"on project {submission.project.project_title} was "
                            f"not approved. Reason: {comments or 'No reason recorded'}."
                        ),
                        purpose="payment-rejected",
                        actor=request.user,
                        request=request,
                    )
                except PaymentSmsError as exc:
                    messages.warning(
                        request,
                        f'Payment rejected, but the contractor SMS could not be '
                        f'sent: {exc}'
                    )

            if submission.submitted_by:
                notify(
                    submission.submitted_by,
                    'update',
                    f'Payment request {action}',
                    f'Your invoice for {submission.project.project_title} was marked {action}.',
                    link=reverse('contractor_performance'),
                )
            messages.success(request, f'Payment request marked {action}.')
        elif submission_type == 'milestone' and action in {'approved', 'rejected'}:
            submission = get_object_or_404(
                Milestone.objects.select_related('project'),
                pk=int(submission_id),
                verification_status='pending',
            )
            if action == 'rejected' and not comments:
                messages.error(request, 'Add a reviewer comment when rejecting a milestone.')
                return redirect('contractor_review_queue')
            submission.verification_status = action
            submission.verification_comments = comments
            submission.verified_by = request.user
            submission.verified_at = timezone.now()
            submission.save(update_fields=[
                'verification_status', 'verification_comments', 'verified_by', 'verified_at',
            ])
            audit(request, f'milestone_verification_{action}', submission, project=submission.project)
            messages.success(request, f'Milestone marked {action}.')
        else:
            messages.error(request, 'Choose a valid review action.')
        return redirect('contractor_review_queue')

    return render(request, 'contractors/review_queue.html', {
        'pending_reports': StageReport.objects.filter(
            review_status='pending'
        ).select_related('project', 'reported_by').prefetch_related('images', 'attachments').order_by('created_at'),
        'pending_payments': ContractorPaymentRequest.objects.filter(
            status='pending'
        ).select_related('project', 'contractor', 'submitted_by').order_by('created_at'),
        'approved_payments': ContractorPaymentRequest.objects.filter(
            status='approved'
        ).select_related('project', 'contractor', 'submitted_by').order_by('created_at'),
        'pending_milestones': Milestone.objects.filter(
            verification_status='pending'
        ).select_related('project', 'stage').order_by('due_date'),
    })


def _apply_mpesa_callbacks(payment):
    if not payment.mpesa_conversation_id or not payment.mpesa_originator_conversation_id:
        return
    callback_events = MpesaCallback.objects.filter(
        conversation_id=payment.mpesa_conversation_id,
        originator_conversation_id=payment.mpesa_originator_conversation_id,
        processed_at__isnull=True,
    ).order_by('received_at', 'pk')
    for callback in callback_events:
        with transaction.atomic():
            current_payment = ContractorPaymentRequest.objects.select_for_update().get(pk=payment.pk)
            current_callback = MpesaCallback.objects.select_for_update().get(pk=callback.pk)
            if current_callback.processed_at:
                continue
            now = timezone.now()
            if current_payment.disbursement_status != 'pending' or current_payment.status != 'approved':
                current_callback.processed_at = now
                current_callback.save(update_fields=['processed_at'])
                continue
            if current_callback.callback_type == 'timeout':
                current_payment.mpesa_result_description = (
                    current_callback.result_description or 'Safaricom reported a queue timeout; final result pending.'
                )
                current_payment.save(update_fields=['mpesa_result_description', 'updated_at'])
            elif current_callback.result_code == 0:
                if not current_callback.transaction_receipt:
                    current_payment.mpesa_result_description = (
                        'Safaricom reported success without a transaction receipt; manual reconciliation required.'
                    )
                    current_payment.save(update_fields=['mpesa_result_description', 'updated_at'])
                    logger.error('Successful M-Pesa callback for payment %s had no receipt.', payment.pk)
                else:
                    current_payment.status = 'paid'
                    current_payment.disbursement_status = 'successful'
                    current_payment.disbursement_reference = current_callback.transaction_receipt
                    current_payment.mpesa_result_code = current_callback.result_code
                    current_payment.mpesa_result_description = current_callback.result_description
                    current_payment.paid_at = now
                    current_payment.paid_by = None
                    current_payment.save(update_fields=[
                        'status', 'disbursement_status', 'disbursement_reference',
                        'mpesa_result_code', 'mpesa_result_description', 'paid_at',
                        'paid_by', 'updated_at',
                    ])

                    # Notify the contractor by SMS once Safaricom confirms the
                    # disbursement, and record the message in the audit trail.
                    try:
                        send_payment_sms(
                            current_payment,
                            (
                                f"GovTracker payment confirmed: KES {current_payment.amount:,.2f} "
                                f"for '{current_payment.title}' on project "
                                f"{current_payment.project.project_title} has been paid "
                                f"to your M-Pesa. Transaction: "
                                f"{current_callback.transaction_receipt}."
                            ),
                            purpose="payout-confirmed",
                        )
                    except PaymentSmsError as exc:
                        logger.warning(
                            'M-Pesa payout %s succeeded but contractor SMS failed: %s',
                            current_payment.pk, exc,
                        )

                    AuditLog.objects.create(
                        action='mpesa_payment_succeeded',
                        model_name='ContractorPaymentRequest',
                        object_id=current_payment.pk,
                        project=current_payment.project,
                        changes={
                            'disbursement_status': 'successful',
                            'disbursement_reference': current_callback.transaction_receipt,
                        },
                    )
            else:
                current_payment.disbursement_status = 'failed'
                current_payment.mpesa_result_code = current_callback.result_code
                current_payment.mpesa_result_description = current_callback.result_description
                current_payment.save(update_fields=[
                    'disbursement_status', 'mpesa_result_code',
                    'mpesa_result_description', 'updated_at',
                ])
                AuditLog.objects.create(
                    action='mpesa_payment_failed',
                    model_name='ContractorPaymentRequest',
                    object_id=current_payment.pk,
                    project=current_payment.project,
                    changes={
                        'disbursement_status': 'failed',
                        'result_code': current_callback.result_code,
                        'result_description': current_callback.result_description,
                    },
                )
            current_callback.processed_at = now
            current_callback.save(update_fields=['processed_at'])


def _receive_mpesa_callback(request, token, callback_type):
    configured_token = getattr(settings, 'MPESA_CALLBACK_TOKEN', '')
    if not configured_token or not constant_time_compare(token, configured_token):
        return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Not found.'}, status=404)
    try:
        payload = json.loads(request.body.decode('utf-8'))
        result = payload['Result']
        conversation_id = str(result['ConversationID'])
        originator_conversation_id = str(result['OriginatorConversationID'])
        result_code = int(result['ResultCode']) if 'ResultCode' in result else None
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Invalid callback payload.'}, status=400)
    if callback_type == 'result' and result_code is None:
        return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Missing result code.'}, status=400)

    callback, _created = MpesaCallback.objects.get_or_create(
        callback_type=callback_type,
        conversation_id=conversation_id,
        originator_conversation_id=originator_conversation_id,
        defaults={
            'result_code': result_code,
            'result_description': str(result.get('ResultDesc', '')),
            'transaction_receipt': str(result.get('TransactionReceipt', '')),
        },
    )
    payment = ContractorPaymentRequest.objects.filter(
        mpesa_conversation_id=conversation_id,
        mpesa_originator_conversation_id=originator_conversation_id,
    ).first()
    if payment:
        _apply_mpesa_callbacks(payment)
    else:
        logger.info('Received M-Pesa %s callback before payout identifiers were stored.', callback_type)
    return JsonResponse({'ResultCode': 0, 'ResultDesc': 'Accepted'})


@login_required(login_url='login')
def mpesa_checkout(request):
    form = MpesaCheckoutForm(request.POST or None)
    if request.method == 'POST' and form.is_valid():
        try:
            phone = normalize_kenyan_phone(form.cleaned_data['phone_number'])
        except ValueError as exc:
            form.add_error('phone_number', str(exc))
        else:
            payment = MpesaPayment.objects.create(
                user=request.user,
                amount=form.cleaned_data['amount'],
                phone_number=phone,
                description=form.cleaned_data['description'],
                result_description='STK request is being submitted.',
            )
            try:
                result = submit_stk_push(payment, phone, get_access_token())
            except DarajaRejected as exc:
                payment.status = 'failed'
                payment.result_description = str(exc)
                payment.save(update_fields=['status', 'result_description', 'updated_at'])
                messages.error(request, f'M-Pesa rejected the payment: {exc}')
                return redirect('mpesa_checkout')
            except DarajaError as exc:
                # Keep uncertain requests pending: a prompt may have reached the handset.
                payment.result_description = str(exc)
                payment.save(update_fields=['result_description', 'updated_at'])
                messages.warning(request, 'The payment outcome is not confirmed. Check payment history before retrying.')
                return redirect('mpesa_payment_history')
            payment.checkout_request_id = result['CheckoutRequestID']
            payment.merchant_request_id = result.get('MerchantRequestID', '')
            payment.result_description = result.get('ResponseDescription', 'STK prompt sent to your phone.')
            payment.save(update_fields=[
                'checkout_request_id', 'merchant_request_id', 'result_description', 'updated_at',
            ])
            messages.success(request, 'Check your phone and enter your M-Pesa PIN to complete the payment.')
            return redirect('mpesa_payment_history')
    return render(request, 'payments/mpesa_checkout.html', {'form': form})


@login_required(login_url='login')
def mpesa_payment_history(request):
    return render(request, 'payments/mpesa_history.html', {
        'payments': MpesaPayment.objects.filter(user=request.user).order_by('-created_at')[:50],
    })


def mpesa_stk_callback(request, token):
    configured_token = getattr(settings, 'MPESA_CALLBACK_TOKEN', '')
    if not configured_token or not constant_time_compare(token, configured_token):
        return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Not found.'}, status=404)
    try:
        payload = json.loads(request.body.decode('utf-8'))
        callback = payload['Body']['stkCallback']
        checkout_id = str(callback['CheckoutRequestID'])
        result_code = int(callback['ResultCode'])
    except (UnicodeDecodeError, json.JSONDecodeError, KeyError, TypeError, ValueError):
        return JsonResponse({'ResultCode': 1, 'ResultDesc': 'Invalid callback payload.'}, status=400)
    payment = MpesaPayment.objects.filter(checkout_request_id=checkout_id).first()
    if payment and payment.status == 'pending':
        payment.result_code = result_code
        payment.result_description = str(callback.get('ResultDesc', ''))
        if result_code == 0:
            callback_metadata = callback.get('CallbackMetadata') or {}
            metadata = (callback_metadata.get('Item') or []) if isinstance(callback_metadata, dict) else []
            values = {item.get('Name'): item.get('Value') for item in metadata if isinstance(item, dict)}
            receipt = str(values.get('MpesaReceiptNumber', ''))
            callback_amount = values.get('Amount')
            # Do not mark a collection successful without a receipt and matching amount.
            try:
                amount_matches = callback_amount is not None and Decimal(str(callback_amount)) == payment.amount
            except InvalidOperation:
                amount_matches = False
            if receipt and amount_matches:
                payment.status = 'successful'
                payment.receipt_number = receipt
            else:
                payment.result_description = 'Success callback omitted the receipt or amount did not match; reconciliation required.'
        else:
            payment.status = 'failed'
        payment.save(update_fields=[
            'status', 'result_code', 'result_description', 'receipt_number', 'updated_at',
        ])
    return JsonResponse({'ResultCode': 0, 'ResultDesc': 'Accepted'})


@csrf_exempt
@require_POST
def mpesa_result_callback(request, token):
    return _receive_mpesa_callback(request, token, 'result')


@csrf_exempt
@require_POST
def mpesa_timeout_callback(request, token):
    return _receive_mpesa_callback(request, token, 'timeout')


@csrf_exempt
@require_POST
def mpesa_stk_callback_endpoint(request, token):
    return mpesa_stk_callback(request, token)


@login_required
def citizen_evidence(request):

    projects = Project.objects.all()
    stages = ProjectStage.objects.all()

    evidence_qs = CitizenEvidence.objects.all().order_by('-created_at')
    paginator = Paginator(evidence_qs, 10)  # 10 evidence items per page
    page_number = request.GET.get('page', 1)
    evidence = paginator.get_page(page_number)

    return render(request, 'citizen/evidence.html', {
        'projects': projects,
        'stages': stages,
        'evidence': evidence,
        'paginator': paginator,
    })


@login_required
def citizen_evidence_detail(request, pk):
    evidence = get_object_or_404(CitizenEvidence.objects.select_related('user', 'project', 'stage', 'verified_by'), id=pk)

    from .workflow import OFFICER_ROLES
    is_official = request.user.is_superuser or (getattr(request.user, 'role', None) in OFFICER_ROLES)
    is_owner = evidence.user_id == request.user.id

    # Any logged-in user may VIEW the evidence record, but only the citizen who
    # submitted it and authorized officials can post responses.
    can_respond = is_official or is_owner

    # Endless communication: the two parties may keep exchanging messages
    # until they both confirm agreement. Once agreed, the thread is closed.
    dialogue_open = evidence.is_agreed is False

    responses = evidence.responses.select_related('user').order_by('created_at')

    if request.method == 'POST':
        action = (request.POST.get('action') or 'respond').strip()

        # ── Party confirms / withdraws agreement ─────────────────────
        if action in ('agree', 'withdraw_agreement'):
            if not can_respond:
                messages.error(request, 'Only the submitter and authorized officials can change agreement status.')
                return redirect('citizen_evidence_detail', pk=evidence.pk)
            party = 'official' if is_official else 'citizen'
            agreed = action == 'agree'
            if agreed and evidence.is_agreed:
                messages.info(request, 'Agreement was already reached on this evidence.')
                return redirect('citizen_evidence_detail', pk=evidence.pk)
            evidence.set_party_agreement(party, agreed)
            from .models import Notification
            if evidence.is_agreed:
                Notification.objects.create(
                    user=evidence.user,
                    notification_type='system',
                    title='Agreement reached on evidence report',
                    message=f"Both parties agreed on the evidence \"{evidence.title}\". The conversation is now closed.",
                    link=f"/citizen/evidence/{evidence.pk}/",
                )
                messages.success(request, 'Agreement reached — the discussion on this evidence is now closed.')
            elif agreed:
                other = evidence.user if is_official else None
                if other:
                    Notification.objects.create(
                        user=other,
                        notification_type='system',
                        title='Agreement confirmation needed',
                        message=f"The {party} marked agreement on \"{evidence.title}\". Please confirm your agreement to close this discussion.",
                        link=f"/citizen/evidence/{evidence.pk}/",
                    )
                messages.success(request, 'You marked agreement. Waiting for the other party to confirm.')
            else:
                messages.info(request, 'You withdrew your agreement — the discussion is open again.')
            return redirect('citizen_evidence_detail', pk=evidence.pk)

        # ── Post a message in the thread ──────────────────────────────
        message = (request.POST.get('response_message') or '').strip()
        if not message:
            messages.error(request, 'Please write a message before posting your response.')
        elif evidence.is_agreed:
            messages.error(request, 'Agreement was reached on this evidence, so the conversation is closed.')
        else:
            from .models import EvidenceResponse, Notification
            if not can_respond:
                messages.error(request, 'Only the submitter and authorized officials can post responses here.')
                return redirect('citizen_evidence_detail', pk=evidence.pk)
            response = EvidenceResponse.objects.create(
                evidence=evidence,
                user=request.user,
                author_type='official' if is_official else 'citizen',
                message=message,
            )

            # A reply keeps the dialogue alive: pending evidence moves to
            # 'under_discussion', and a rejected record the citizen disputes
            # re-opens for further exchange until agreement is met.
            if is_owner and evidence.status == 'rejected':
                evidence.status = 'under_discussion'
                evidence.review_notes = None
                evidence.verified_by = None
                evidence.verified_at = None
                evidence.official_agreed = False
                evidence.save(update_fields=['status', 'review_notes', 'verified_by', 'verified_at', 'official_agreed'])
            else:
                evidence.mark_under_discussion()

            # Notify the other party about the new reply.
            if is_official and not is_owner:
                Notification.objects.create(
                    user=evidence.user,
                    notification_type='system',
                    title='New response on your evidence report',
                    message=f"An official responded to your evidence \"{evidence.title}\": {message[:150]}",
                    link=f"/citizen/evidence/{evidence.pk}/",
                )
                messages.success(request, 'Your response has been posted and the citizen has been notified.')
            elif is_owner:
                # Notify officials who have previously engaged with this evidence.
                from .models import User as UserModel
                officials = UserModel.objects.filter(
                    Q(is_superuser=True) | Q(role__in=OFFICER_ROLES)
                ).exclude(pk=request.user.pk)
                reviewed_official_ids = set(
                    evidence.responses.filter(author_type='official').values_list('user_id', flat=True)
                )
                if evidence.verified_by_id:
                    reviewed_official_ids.add(evidence.verified_by_id)
                if reviewed_official_ids:
                    officials = officials.filter(pk__in=reviewed_official_ids)
                for official in officials[:20]:
                    Notification.objects.create(
                        user=official,
                        notification_type='system',
                        title='Citizen replied to an evidence report',
                        message=f"{request.user.get_full_name() or request.user.username} replied on \"{evidence.title}\": {message[:150]}",
                        link=f"/citizen/evidence/{evidence.pk}/",
                    )
                messages.success(request, 'Your reply has been posted.')
            else:
                messages.success(request, 'Your response has been posted.')

            return redirect('citizen_evidence_detail', pk=evidence.pk)

    return render(request, 'citizen/evidence_detail.html', {
        'evidence': evidence,
        'responses': responses,
        'is_official': is_official,
        'is_owner': is_owner,
        'can_verify': is_official and evidence.status in ('pending', 'under_discussion'),
        'can_respond': (is_official or is_owner) and not evidence.is_agreed,
        'dialogue_open': dialogue_open,
        'citizen_agreed': evidence.citizen_agreed,
        'official_agreed': evidence.official_agreed,
        'is_agreed': evidence.is_agreed,
    })


@login_required
def submit_evidence(request):
    if request.method == "POST":
        form = CitizenEvidenceForm(request.POST, request.FILES)
        if form.is_valid():
            evidence = form.save(commit=False)
            evidence.user = request.user
            evidence.status = 'pending'

            # Guard: uploaded file should match the declared evidence type
            f = request.FILES.get('file')
            if f:
                if f.size > 25 * 1024 * 1024:  # 25 MB cap
                    messages.error(request, "File too large — maximum size is 25 MB.")
                    return redirect('citizen_evidence')
                ctype = f.content_type or ''
                etype = evidence.evidence_type
                type_ok = (
                    (etype == 'photo' and ctype.startswith('image/')) or
                    (etype == 'video' and ctype.startswith('video/')) or
                    (etype == 'audio' and ctype.startswith('audio/')) or
                    (etype in ('document', 'other'))  # any file acceptable
                )
                if not type_ok:
                    messages.error(request, f"The uploaded file does not match the selected evidence type ({evidence.get_evidence_type_display()}).")
                    return redirect('citizen_evidence')

            evidence.save()
            messages.success(request, 'Citizen evidence submitted successfully for verification.')
            return redirect('citizen_evidence')

        # Show human-friendly validation errors instead of silently swallowing them
        for field, errors in form.errors.items():
            label = form.fields.get(field).label if form.fields.get(field) else field
            for error in errors:
                messages.error(request, f"{label}: {error}")

    return redirect('citizen_evidence')


@login_required
def verify_evidence(request, pk):
    """Officer action: verify or reject a citizen evidence record."""
    evidence = get_object_or_404(CitizenEvidence, pk=pk)
    is_officer = request.user.is_superuser or (getattr(request.user, 'role', None) in OFFICER_ROLES)
    if not is_officer:
        messages.error(request, 'Only authorized officers can verify evidence.')
        return redirect('citizen_evidence_detail', pk=evidence.pk)
    if not user_has_permission(request.user, 'can_verify_evidence'):
        messages.error(request, 'Your role does not grant the permission to verify citizen evidence.')
        return redirect('citizen_evidence_detail', pk=evidence.pk)

    if request.method == 'POST':
        action = request.POST.get('action')
        notes = (request.POST.get('review_notes') or '').strip()
        if action == 'verify':
            if evidence.is_agreed:
                messages.error(request, 'Agreement was reached on this evidence — its outcome can no longer be changed.')
                return redirect('citizen_evidence_detail', pk=evidence.pk)
            evidence.verify(request.user, notes)
            messages.success(request, 'Evidence marked as verified.')
        elif action == 'reject':
            if evidence.is_agreed:
                messages.error(request, 'Agreement was reached on this evidence — its outcome can no longer be changed.')
                return redirect('citizen_evidence_detail', pk=evidence.pk)
            if not notes:
                messages.error(request, 'Please add a comment when rejecting evidence.')
                return redirect('citizen_evidence_detail', pk=evidence.pk)
            evidence.reject(request.user, notes)
            messages.success(request, 'Evidence rejected with reviewer comment.')
        else:
            messages.error(request, 'Invalid action.')

    return redirect('citizen_evidence_detail', pk=evidence.pk)


@login_required(login_url='login')
def budget_dashboard(request):
    query = request.GET.get('q', '').strip()
    start_date = request.GET.get('start_date', '')
    end_date = request.GET.get('end_date', '')

    budgets = Budget.objects.select_related('project', 'project__project_division').all()
    expenses = ProjectExpense.objects.select_related('project', 'recorded_by').order_by('-date', '-id')

    if query:
        budgets = budgets.filter(
            Q(project__project_title__icontains=query) |
            Q(notes__icontains=query) |
            Q(fiscal_year__icontains=query)
        )
        expenses = expenses.filter(
            Q(title__icontains=query) |
            Q(description__icontains=query) |
            Q(project__project_title__icontains=query) |
            Q(category__icontains=query)
        )

    if start_date:
        expenses = expenses.filter(date__gte=start_date)
    if end_date:
        expenses = expenses.filter(date__lte=end_date)

    # Aggregates
    total_budget = Budget.objects.aggregate(Sum('allocated_amount'))['allocated_amount__sum'] or Decimal('0.00')
    if not total_budget:
        total_budget = Project.objects.aggregate(Sum('project_Budgeting'))['project_Budgeting__sum'] or Decimal('0.00')

    total_spent_budget = Budget.objects.aggregate(Sum('spent_amount'))['spent_amount__sum'] or Decimal('0.00')
    total_expense_sum = expenses.aggregate(Sum('amount'))['amount__sum'] or Decimal('0.00')
    total_spent = max(total_spent_budget, total_expense_sum)

    remaining = total_budget - total_spent
    utilization_rate = round(float((total_spent / total_budget) * 100), 2) if total_budget else 0.0

    # Attach properties for template rendering
    budget_list = []
    for b in budgets:
        rem = (b.allocated_amount or Decimal('0.00')) - (b.spent_amount or Decimal('0.00'))
        pct = b.utilization_rate
        budget_list.append({
            'obj': b,
            'id': b.id,
            'project': b.project,
            'allocated_amount': b.allocated_amount,
            'spent_amount': b.spent_amount,
            'remaining_budget': rem,
            'percentage_used': pct,
            'fiscal_year': b.fiscal_year,
            'notes': b.notes,
        })

    context = {
        'budgets': budget_list,
        'spendings': expenses[:25],
        'can_manage_project_work': request.user.role in PROJECT_WORKER_ROLES,
        'total_budget': total_budget,
        'total_spent': total_spent,
        'remaining': remaining,
        'utilization_rate': utilization_rate,
        'query': query,
        'start_date': start_date,
        'end_date': end_date,
    }
    return render(request, 'finance/budget_dashboard.html', context)


@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def add_budget(request):
    if not user_has_permission(request.user, 'can_allocate_budget'):
        messages.error(request, 'Your role does not grant permission to allocate budgets.')
        return redirect('budget_dashboard')
    if request.method == "POST":
        project_id = request.POST.get('project', '')
        budget_instance = (
            Budget.objects.filter(project_id=project_id).order_by('pk').first()
            if project_id.isdigit() else None
        )
        form = BudgetForm(request.POST, request.FILES, instance=budget_instance)
        if form.is_valid():
            project = form.cleaned_data['project']
            reason = (form.cleaned_data.get('notes') or '').strip()
            current_amount = project.project_Budgeting
            proposed_amount = form.cleaned_data['allocated_amount']
            if current_amount != proposed_amount and not reason:
                form.add_error('notes', 'A written justification is required when the approved project budget changes.')
            else:
                with transaction.atomic():
                    project = Project.objects.select_for_update().get(pk=project.pk)
                    budget = form.save()
                    project.project_Budgeting = budget.allocated_amount
                    project.amount_spent = budget.spent_amount
                    project.save()
                    if current_amount != proposed_amount:
                        change = ProjectChangeRequest(
                            project=project,
                            proposed_budget=proposed_amount,
                            reason=reason,
                            status='approved',
                            requested_by=request.user,
                            reviewed_by=request.user,
                            reviewed_at=timezone.now(),
                            reviewer_comments='Approved through the authorized budget-allocation workflow.',
                        )
                        change.full_clean()
                        change.save()
                        if current_amount is not None:
                            BudgetRevision.objects.create(
                                budget=budget,
                                old_amount=current_amount,
                                new_amount=proposed_amount,
                                reason=reason,
                                approved_by=request.user,
                            )
                        audit(
                            request,
                            'project_budget_revised',
                            change,
                            project=project,
                            changes={'old_amount': str(current_amount), 'new_amount': str(proposed_amount)},
                        )
                messages.success(request, f"Budget allocated successfully for {project.project_title}!")
                return redirect('budget_dashboard')
    else:
        form = BudgetForm()

    return render(request, 'finance/add_budget.html', {'form': form})


@login_required(login_url='login')
def add_expense(request):
    if getattr(request.user, 'role', None) not in PROJECT_WORKER_ROLES:
        return HttpResponseForbidden("Only project delivery professionals can add project expenses.")

    contractor_projects = assigned_projects(request.user)
    if request.method == "POST":
        form = ProjectExpenseForm(request.POST, request.FILES)
        form.fields['project'].queryset = contractor_projects
        project_id = request.POST.get('project')
        if not project_id or not contractor_projects.filter(pk=project_id).exists():
            return HttpResponseForbidden("You can only add expenses to projects assigned to you.")
        if form.is_valid():
            expense = form.save(commit=False)
            if request.user.is_authenticated:
                expense.recorded_by = request.user
            if not expense.date:
                expense.date = timezone.localdate()
            expense.save()

            if expense.project:
                proj = expense.project
                proj.amount_spent = (proj.amount_spent or Decimal('0.00')) + expense.amount
                proj.save()

                budget = Budget.objects.filter(project=proj).first()
                if budget:
                    budget.spent_amount = (budget.spent_amount or Decimal('0.00')) + expense.amount
                    budget.save()
                else:
                    Budget.objects.create(
                        project=proj,
                        allocated_amount=proj.project_Budgeting or Decimal('0.00'),
                        spent_amount=expense.amount
                    )

            messages.success(request, f"Expense recorded successfully for {expense.project.project_title if expense.project else 'Project'}!")
            return redirect('budget_dashboard')
    else:
        form = ProjectExpenseForm()
        form.fields['project'].queryset = contractor_projects

    return render(request, 'finance/add_expenses.html', {'form': form})

@login_required(login_url='login')
def track_application(request):
    query = request.GET.get('q', '').strip()

    if request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES):
        applications = TenderApplication.objects.select_related('tender', 'tender__project', 'applicant', 'tender__awarded_to').all().order_by('-submitted_at')
    else:
        applications = TenderApplication.objects.filter(applicant=request.user).select_related('tender', 'tender__project', 'tender__awarded_to').order_by('-submitted_at')

    if query:
        applications = applications.filter(
            Q(tender__title__icontains=query) |
            Q(tender__reference_number__icontains=query) |
            Q(company_name__icontains=query) |
            Q(status__icontains=query)
        )

    context = {
        'applications': applications,
        'total_applications': applications.count(),
        'awarded_count': applications.filter(status='awarded').count(),
        'pending_count': applications.filter(status__in=['submitted', 'under_review', 'shortlisted']).count(),
        'rejected_count': applications.filter(status='rejected').count(),
        'query': query,
    }

    return render(request, 'Track_Application/tracking_application.html', context)

@login_required
def my_documents(request):
    applications = (TenderApplication.objects.filter(applicant=request.user) .select_related("tender", "tender__project").order_by("-submitted_at") )

    return render(request,"My_doc/my_documents.html",context = {
    "applications": applications,
    "review_count": applications.filter(status="under_review").count(),
    "awarded_count": applications.filter(status="awarded").count(),
    "rejected_count": applications.filter(status="rejected").count(),
})

@login_required
def my_bids(request):
    query = request.GET.get('q', '').strip()
    if request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES):
        applications = TenderApplication.objects.select_related('tender', 'tender__project', 'applicant', 'tender__awarded_to').all().order_by('-submitted_at')
    else:
        applications = TenderApplication.objects.filter(applicant=request.user).select_related('tender', 'tender__project', 'tender__awarded_to').order_by('-submitted_at')

    if query:
        applications = applications.filter(
            Q(tender__title__icontains=query) |
            Q(tender__reference_number__icontains=query) |
            Q(company_name__icontains=query)
        )

    total_bids = applications.count()
    awarded_bids = applications.filter(status='awarded').count()
    pending_bids = applications.exclude(status__in=['awarded', 'rejected']).count()
    total_bid_value = sum(float(a.bid_amount or 0) for a in applications)

    return render(request, 'My_bids/bids.html', {
        'applications': applications,
        'query': query,
        'total_bids': total_bids,
        'total_bids': total_bids,
        'awarded_bids': awarded_bids,
        'pending_bids': pending_bids,
        'total_bid_value': total_bid_value,
    })


@login_required(login_url='login')
def create_request(request):
    if request.method == 'POST':
        form = GovernmentRequestForm(request.POST, request.FILES)
        if form.is_valid():
            req = form.save(commit=False)
            req.citizen = request.user
            req.save()
            audit(request, 'created', req, changes={'title': req.title, 'reference_no': req.reference_no})
            messages.success(request, f"Government request '{req.reference_no}' submitted successfully!")
            return redirect('my_requests')
        else:
            messages.error(request, "Failed to submit request. Please check highlighted errors.")
    else:
        form = GovernmentRequestForm()

    return render(request, 'GovRequests/create_request.html', {'form': form})


@login_required(login_url='login')
def my_requests(request):
    query = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()

    requests_qs = GovernmentRequest.objects.filter(citizen=request.user).order_by('-created_at')

    if query:
        requests_qs = requests_qs.filter(
            Q(title__icontains=query) |
            Q(reference_no__icontains=query) |
            Q(description__icontains=query) |
            Q(location__icontains=query)
        )

    if status_filter:
        requests_qs = requests_qs.filter(status=status_filter)

    total_count = requests_qs.count()
    pending_count = requests_qs.filter(status='pending').count()
    resolved_count = requests_qs.filter(status='resolved').count()

    context = {
        'requests': requests_qs,
        'query': query,
        'status_filter': status_filter,
        'total_count': total_count,
        'pending_count': pending_count,
        'resolved_count': resolved_count,
        'status_choices': GovernmentRequest.STATUS_CHOICES,
    }
    return render(request, 'GovRequests/my_requests.html', context)


@login_required(login_url='login')
def all_requests(request):
    query = request.GET.get('q', '').strip()
    status_filter = request.GET.get('status', '').strip()
    category_filter = request.GET.get('category', '').strip()

    requests_qs = GovernmentRequest.objects.select_related('citizen', 'assigned_to', 'responded_by').all().order_by('-created_at')

    if not (request.user.is_superuser or (hasattr(request.user, 'role') and request.user.role in OFFICER_ROLES)):
        requests_qs = requests_qs.filter(Q(citizen=request.user) | Q(assigned_to=request.user))

    if query:
        requests_qs = requests_qs.filter(
            Q(title__icontains=query) |
            Q(reference_no__icontains=query) |
            Q(description__icontains=query) |
            Q(location__icontains=query) |
            Q(citizen__username__icontains=query)
        )

    if status_filter:
        requests_qs = requests_qs.filter(status=status_filter)

    if category_filter:
        requests_qs = requests_qs.filter(category=category_filter)

    total_count = requests_qs.count()
    pending_count = requests_qs.filter(status='pending').count()
    in_progress_count = requests_qs.filter(status='in_progress').count()
    resolved_count = requests_qs.filter(status='resolved').count()

    form = GovernmentRequestForm()

    context = {
        'requests': requests_qs,
        'form': form,
        'query': query,
        'status_filter': status_filter,
        'category_filter': category_filter,
        'total_count': total_count,
        'pending_count': pending_count,
        'in_progress_count': in_progress_count,
        'resolved_count': resolved_count,
        'status_choices': GovernmentRequest.STATUS_CHOICES,
        'category_choices': GovernmentRequest.CATEGORY_CHOICES,
    }
    return render(request, 'GovRequests/all_requests.html', context)


@login_required(login_url='login')
def request_detail(request, pk):
    req = get_object_or_404(GovernmentRequest.objects.select_related('citizen', 'assigned_to', 'responded_by'), pk=pk)
    return render(request, 'GovRequests/request_detail.html', {'gov_request': req})


@login_required(login_url='login')
def respond_request(request, pk):
    req = get_object_or_404(GovernmentRequest, pk=pk)
    if not user_has_permission(request.user, 'can_respond_requests'):
        messages.error(request, 'You do not have permission to respond to government requests.')
        return redirect('request_detail', pk=pk)

    if request.method == 'POST':
        response_text = request.POST.get('response') or request.POST.get('official_response')
        new_status = request.POST.get('status') or 'responded'

        req.official_response = response_text
        req.responded_by = request.user
        req.responded_at = django_timezone.now()
        req.status = new_status
        req.save()

        record_request_status_change(req, new_status, actor=request.user,
                                      source='manual', note=(response_text or '')[:255])
        audit(request, 'responded_request', req, changes={'status': req.status})
        notify(req.citizen, 'system', 'Request Response', f'An official response was posted for {req.reference_no or req.title}.', f'/government-requests/{req.id}/')
        messages.success(request, f"Response saved for Request #{req.reference_no or req.id}.")
        return redirect('request_detail', pk=req.id)

    return render(request, 'GovRequests/respond_request.html', {'gov_request': req})


@login_required(login_url='login')
def close_request(request, pk):
    req = get_object_or_404(GovernmentRequest, pk=pk)
    if not user_has_permission(request.user, 'can_close_requests'):
        messages.error(request, 'You do not have permission to close government requests.')
        return redirect('request_detail', pk=pk)
    old_status = req.status
    req.status = 'closed'
    req.save()
    record_request_status_change(req, 'closed', actor=request.user, source='manual')
    audit(request, 'closed_request', req, changes={'status': 'closed', 'old_status': old_status})
    messages.info(request, f"Request '{req.reference_no or req.title}' marked as closed.")
    return redirect('all_requests')

def progress_report(request):
    projects = Project.objects.all()

    total_projects = projects.count()
    completed = projects.filter(project_status='completed').count()
    ongoing = projects.filter(project_status='ongoing').count()
    delayed = projects.filter(project_status='delayed').count()
    upcoming = projects.filter(project_status='upcoming').count()

    # Progress % (basic logic)
    progress_percentage = 0
    if total_projects > 0:
        progress_percentage = int((completed / total_projects) * 100)

    context = {
        'total_projects': total_projects,
        'completed': completed,
        'ongoing': ongoing,
        'delayed': delayed,
        'upcoming': upcoming,
        'progress_percentage': progress_percentage,
        'projects': projects
    }
    return render(request, 'Reports/progress_report.html', context)


@login_required(login_url='login')
def export_progress_pdf(request):
    projects = Project.objects.all()
    total_projects = projects.count()
    completed = projects.filter(project_status='completed').count()
    ongoing = projects.filter(project_status='ongoing').count()
    delayed = projects.filter(project_status='delayed').count()
    upcoming = projects.filter(project_status='upcoming').count()

    progress_percentage = 0
    if total_projects > 0:
        progress_percentage = int((completed / total_projects) * 100)

    context = {
        'total_projects': total_projects,
        'completed': completed,
        'ongoing': ongoing,
        'delayed': delayed,
        'upcoming': upcoming,
        'progress_percentage': progress_percentage,
        'projects': projects,
        'today': timezone.localdate(),
    }
    template = get_template('Reports/progress_report_pdf.html')
    html = template.render(context)

    options = {
        'page-size': 'A4',
        'margin-top': '2cm',
        'margin-right': '2cm',
        'margin-bottom': '2cm',
        'margin-left': '2cm',
        'encoding': 'UTF-8',
        'no-outline': None,
    }
    pdf = pdfkit.from_string(html, False, options=options)

    response = HttpResponse(pdf, content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="progress_report.pdf"'
    return response


@login_required(login_url='login')
def export_progress_excel(request):
    projects = Project.objects.all()

    wb = Workbook()
    ws = wb.active
    ws.title = "Progress Report"

    headers = ['Project Title', 'Status', 'Progress %', 'Budget', 'Amount Spent', 'Start Date', 'End Date']
    ws.append(headers)

    for p in projects:
        ws.append([
            p.project_title or 'Untitled',
            p.project_status or 'draft',
            getattr(p, 'progress', 0) or 0,
            float(p.project_Budgeting) if getattr(p, 'project_Budgeting', None) else 0,
            float(p.amount_spent) if getattr(p, 'amount_spent', None) else 0,
            p.start_date.strftime('%Y-%m-%d') if p.start_date else '',
            p.end_date.strftime('%Y-%m-%d') if p.end_date else '',
        ])

    from io import BytesIO
    buffer = BytesIO()
    wb.save(buffer)
    buffer.seek(0)

    response = HttpResponse(
        buffer.read(),
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename="progress_report.xlsx"'
    return response


@login_required
def account_settings(request):
    user = request.user

    if request.method == 'POST':
        user.name = request.POST.get('name')
        user.email = request.POST.get('email')
        user.notifications_enabled = request.POST.get('notifications_enabled') == 'on'

        # Profile Image
        if request.FILES.get('profile'):
            user.profile = request.FILES.get('profile')

        user.save()
        messages.success(request, "Settings updated successfully")

        return redirect('account_settings')

    return render(request, 'account_settings.html', {'user': user})


@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def system_reports(request):
    # ── Projects ──
    projects = Project.objects.all()
    total_projects = projects.count()
    completed_projects = projects.filter(project_status='completed').count()
    ongoing_projects = projects.filter(project_status='ongoing').count()
    upcoming_projects = projects.filter(project_status='upcoming').count()
    delayed_projects = projects.filter(project_status='delayed').count()
    stalled_projects = projects.filter(project_status='stalled').count()
    draft_projects = projects.filter(project_status='draft').count()
    cancelled_projects = projects.filter(project_status='cancelled').count()
    suspended_projects = projects.filter(project_status='suspended').count()

    # ── Budget & Finance ──
    total_budget_allocated = projects.aggregate(total=Sum('project_Budgeting'))['total'] or 0
    total_budget_spent = projects.aggregate(total=Sum('amount_spent'))['total'] or 0
    total_budget_remaining = total_budget_allocated - total_budget_spent
    budget_utilization = round(float(total_budget_spent / total_budget_allocated * 100), 1) if total_budget_allocated else 0

    budgets = Budget.objects.all()
    total_budget_records = budgets.count()
    total_allocated_budget = budgets.aggregate(total=Sum('allocated_amount'))['total'] or 0
    total_spent_budget = budgets.aggregate(total=Sum('spent_amount'))['total'] or 0

    expenses = ProjectExpense.objects.all()
    total_expenses = expenses.count()
    total_expense_amount = expenses.aggregate(total=Sum('amount'))['total'] or 0

    # ── Users ──
    users = User.objects.all()
    total_users = users.count()
    verified_users = users.filter(is_verified=True).count()
    unverified_users = users.filter(is_verified=False).count()
    superusers = users.filter(is_superuser=True).count()
    citizens = users.filter(role='citizen').count()
    officials = users.filter(role__in=['official', 'staff', 'admin', 'auditor', 'manager']).count()
    contractors = users.filter(role='contractor').count()

    # ── Tenders ──
    tenders = Tender.objects.all()
    total_tenders = tenders.count()
    published_tenders = tenders.filter(status='published').count()
    closed_tenders = tenders.filter(status='closed').count()
    evaluating_tenders = tenders.filter(status='evaluating').count()
    awarded_tenders = tenders.filter(status='awarded').count()
    cancelled_tenders = tenders.filter(status='cancelled').count()
    draft_tenders = tenders.filter(status='draft').count()

    tender_applications = TenderApplication.objects.all()
    total_applications = tender_applications.count()
    submitted_apps = tender_applications.filter(status='submitted').count()
    under_review_apps = tender_applications.filter(status='under_review').count()
    shortlisted_apps = tender_applications.filter(status='shortlisted').count()
    rejected_apps = tender_applications.filter(status='rejected').count()
    awarded_apps = tender_applications.filter(status='awarded').count()

    # ── Government Requests ──
    requests = GovernmentRequest.objects.all()
    total_requests = requests.count()
    pending_requests = requests.filter(status='pending').count()
    in_progress_requests = requests.filter(status='in_progress').count()
    responded_requests = requests.filter(status='responded').count()
    resolved_requests = requests.filter(status='resolved').count()
    rejected_requests = requests.filter(status='rejected').count()
    closed_requests = requests.filter(status='closed').count()

    # ── Issues ──
    issues = ReportIssue.objects.all()
    total_issues = issues.count()
    pending_issues = issues.filter(status='pending').count()
    investigating_issues = issues.filter(status='investigating').count()
    resolved_issues = issues.filter(status='resolved').count()
    dismissed_issues = issues.filter(status='dismissed').count()
    critical_issues = issues.filter(severity='critical').count()
    high_issues = issues.filter(severity='high').count()

    # ── Milestones & Stages ──
    milestones = Milestone.objects.all()
    total_milestones = milestones.count()
    completed_milestones = milestones.filter(status='completed').count()
    pending_milestones = milestones.filter(status='pending').count()
    in_progress_milestones = milestones.filter(status='in_progress').count()
    missed_milestones = milestones.filter(status='missed').count()

    stages = ProjectStage.objects.all()
    total_stages = stages.count()

    # ── Feedback & Testimonials ──
    feedbacks = Feedback.objects.all()
    total_feedback = feedbacks.count()

    testimonials = Testimonial.objects.all()
    total_testimonials = testimonials.count()
    approved_testimonials = testimonials.filter(is_approved=True).count()
    pending_testimonials = testimonials.filter(is_approved=False).count()

    # ── Comments & Participation ──
    comments = Comment.objects.all()
    total_comments = comments.count()

    participations = Participation.objects.all()
    total_participations = participations.count()

    # ── Media & Documents ──
    media_files = Media.objects.all()
    total_media = media_files.count()

    # ── Audit Logs ──
    audit_logs = AuditLog.objects.all()
    total_audit_logs = audit_logs.count()

    # ── Notifications ──
    notifications = Notification.objects.all()
    total_notifications = notifications.count()

    # ── Announcements ──
    announcements = Announcement.objects.all()
    total_announcements = announcements.count()

    # ── Citizen Submissions & Evidence ──
    citizen_submissions = CitizenSubmission.objects.all()
    total_citizen_submissions = citizen_submissions.count()
    pending_submissions = citizen_submissions.filter(status='pending').count()
    reviewed_submissions = citizen_submissions.filter(status='reviewed').count()
    approved_submissions = citizen_submissions.filter(status='approved').count()
    rejected_submissions = citizen_submissions.filter(status='rejected').count()
    resolved_submissions = citizen_submissions.filter(status='resolved').count()
    suggestion_submissions = citizen_submissions.filter(category='suggestion').count()
    complaint_submissions = citizen_submissions.filter(category='complaint').count()
    report_submissions = citizen_submissions.filter(category='report').count()
    commendation_submissions = citizen_submissions.filter(category='commendation').count()

    citizen_evidence = CitizenEvidence.objects.all()
    total_citizen_evidence = citizen_evidence.count()
    verified_evidence = citizen_evidence.filter(status='verified').count()
    unverified_evidence = citizen_evidence.exclude(status='verified').count()

    # ── Participation Activity ──
    active_participations = participations.filter(is_active=True).count()
    inactive_participations = participations.filter(is_active=False).count()
    recent_participations = participations.order_by('-joined_at')[:5]

    # ── Comments Activity ──
    flagged_comments = comments.filter(is_flagged=True).count()
    recent_comments = comments.order_by('-created_at')[:5]

    # ── Feedback & Testimonials ──
    recent_feedback = feedbacks.order_by('-created_at')[:5]
    recent_testimonials = testimonials.order_by('-created_at')[:5]

    # ── Contractors ──
    contractors_list = Contractor.objects.all()
    total_contractors = contractors_list.count()

    # ── Teams ──
    teams = Team.objects.all()
    total_teams = teams.count()

    # ── Project Risks ──
    risks = ProjectRisk.objects.all()
    total_risks = risks.count()
    high_risks = risks.filter(risk_level__in=['high', 'critical']).count()

    # ── Recent activity ──
    recent_projects = projects.order_by('-created_at')[:5]
    recent_requests = requests.order_by('-created_at')[:5]
    recent_issues = issues.order_by('-created_at')[:5]

    # ── Analytics & Charts Data ──
    # Project status distribution (for pie/donut chart)
    status_labels = [choice[1] for choice in Project.STATUS_CHOICES]
    status_counts = []
    for status, label in Project.STATUS_CHOICES:
        status_counts.append(projects.filter(project_status=status).count())

    # Category distribution of citizen submissions
    submission_category_labels = [choice[1] for choice in CitizenSubmission.CATEGORY_CHOICES]
    submission_category_counts = []
    for cat, label in CitizenSubmission.CATEGORY_CHOICES:
        submission_category_counts.append(citizen_submissions.filter(category=cat).count())

    # Monthly project starts (last 6 months)
    monthly_labels = []
    monthly_project_counts = []
    monthly_budget = []
    monthly_spent = []
    today = date.today()
    for i in range(5, -1, -1):
        # Calculate month start
        month_start = today.replace(day=1)
        if i > 0:
            month_start = datetime(today.year, today.month, 1) - timedelta(days=30 * i)
        month_start = month_start.replace(day=1)
        month_end = (month_start + timedelta(days=32)).replace(day=1) - timedelta(days=1)
        monthly_labels.append(month_start.strftime('%b %Y'))

        month_projects = Project.objects.filter(created_at__date__gte=month_start, created_at__date__lte=month_end)
        monthly_project_counts.append(month_projects.count())
        monthly_budget.append(float(month_projects.aggregate(total=Sum('project_Budgeting'))['total'] or 0))
        monthly_spent.append(float(month_projects.aggregate(total=Sum('amount_spent'))['total'] or 0))

    # Completion rate
    completion_rate = round((completed_projects / total_projects * 100), 1) if total_projects else 0

    # Request resolution rate
    resolution_rate = round((resolved_requests / total_requests * 100), 1) if total_requests else 0

    # Issue resolution rate
    issue_resolution_rate = round((resolved_issues / total_issues * 100), 1) if total_issues else 0

    # Testimonial approval rate
    testimonial_approval_rate = round((approved_testimonials / total_testimonials * 100), 1) if total_testimonials else 0

    # Submission approval rate
    submission_approval_rate = round((approved_submissions / total_citizen_submissions * 100), 1) if total_citizen_submissions else 0

    # Participation engagement rate
    participation_rate = round((active_participations / total_participations * 100), 1) if total_participations else 0

    # Evidence verification rate
    evidence_verification_rate = round((verified_evidence / total_citizen_evidence * 100), 1) if total_citizen_evidence else 0

    # Budget analysis for chart
    budget_labels = [p.project_title[:15] + '...' if len(p.project_title) > 15 else p.project_title for p in projects.order_by('-project_Budgeting')[:5]]
    budget_values = [float(p.project_Budgeting or 0) for p in projects.order_by('-project_Budgeting')[:5]]
    spent_values = [float(p.amount_spent or 0) for p in projects.order_by('-project_Budgeting')[:5]]

    context = {
        'today': django_timezone.now(),
        # Projects
        'total_projects': total_projects,
        'completed_projects': completed_projects,
        'ongoing_projects': ongoing_projects,
        'upcoming_projects': upcoming_projects,
        'delayed_projects': delayed_projects,
        'stalled_projects': stalled_projects,
        'draft_projects': draft_projects,
        'cancelled_projects': cancelled_projects,
        'suspended_projects': suspended_projects,

        # Budget & Finance
        'total_budget_allocated': total_budget_allocated,
        'total_budget_spent': total_budget_spent,
        'total_budget_remaining': total_budget_remaining,
        'budget_utilization': budget_utilization,
        'total_budget_records': total_budget_records,
        'total_allocated_budget': total_allocated_budget,
        'total_spent_budget': total_spent_budget,
        'total_expenses': total_expenses,
        'total_expense_amount': total_expense_amount,

        # Users
        'total_users': total_users,
        'verified_users': verified_users,
        'unverified_users': unverified_users,
        'superusers': superusers,
        'citizens': citizens,
        'officials': officials,
        'contractors': contractors,

        # Tenders
        'total_tenders': total_tenders,
        'published_tenders': published_tenders,
        'closed_tenders': closed_tenders,
        'evaluating_tenders': evaluating_tenders,
        'awarded_tenders': awarded_tenders,
        'cancelled_tenders': cancelled_tenders,
        'draft_tenders': draft_tenders,
        'total_applications': total_applications,
        'submitted_apps': submitted_apps,
        'under_review_apps': under_review_apps,
        'shortlisted_apps': shortlisted_apps,
        'rejected_apps': rejected_apps,
        'awarded_apps': awarded_apps,

        # Government Requests
        'total_requests': total_requests,
        'pending_requests': pending_requests,
        'in_progress_requests': in_progress_requests,
        'responded_requests': responded_requests,
        'resolved_requests': resolved_requests,
        'rejected_requests': rejected_requests,
        'closed_requests': closed_requests,

        # Issues
        'total_issues': total_issues,
        'pending_issues': pending_issues,
        'investigating_issues': investigating_issues,
        'resolved_issues': resolved_issues,
        'dismissed_issues': dismissed_issues,
        'critical_issues': critical_issues,
        'high_issues': high_issues,

        # Milestones & Stages
        'total_milestones': total_milestones,
        'completed_milestones': completed_milestones,
        'pending_milestones': pending_milestones,
        'in_progress_milestones': in_progress_milestones,
        'missed_milestones': missed_milestones,
        'total_stages': total_stages,

        # Feedback & Testimonials
        'total_feedback': total_feedback,
        'total_testimonials': total_testimonials,
        'approved_testimonials': approved_testimonials,
        'pending_testimonials': pending_testimonials,

        # Comments & Participation
        'total_comments': total_comments,
        'total_participations': total_participations,

        # Media & Documents
        'total_media': total_media,

        # Audit & Notifications
        'total_audit_logs': total_audit_logs,
        'total_notifications': total_notifications,
        'total_announcements': total_announcements,

        # Citizen Engagement
        'total_citizen_submissions': total_citizen_submissions,
        'pending_submissions': pending_submissions,
        'reviewed_submissions': reviewed_submissions,
        'approved_submissions': approved_submissions,
        'rejected_submissions': rejected_submissions,
        'resolved_submissions': resolved_submissions,
        'suggestion_submissions': suggestion_submissions,
        'complaint_submissions': complaint_submissions,
        'report_submissions': report_submissions,
        'commendation_submissions': commendation_submissions,
        'total_citizen_evidence': total_citizen_evidence,
        'verified_evidence': verified_evidence,
        'unverified_evidence': unverified_evidence,
        'active_participations': active_participations,
        'inactive_participations': inactive_participations,
        'recent_participations': recent_participations,
        'flagged_comments': flagged_comments,
        'recent_comments': recent_comments,
        'recent_feedback': recent_feedback,
        'recent_testimonials': recent_testimonials,

        # Contractors & Teams
        'total_contractors': total_contractors,
        'total_teams': total_teams,

        # Risks
        'total_risks': total_risks,
        'high_risks': high_risks,

        # Recent activity
        'recent_projects': recent_projects,
        'recent_requests': recent_requests,
        'recent_issues': recent_issues,

        # Analytics & Charts
        'status_labels': status_labels,
        'status_counts': status_counts,
        'submission_category_labels': submission_category_labels,
        'submission_category_counts': submission_category_counts,
        'monthly_labels': monthly_labels,
        'monthly_project_counts': monthly_project_counts,
        'monthly_budget': monthly_budget,
        'monthly_spent': monthly_spent,
        'completion_rate': completion_rate,
        'resolution_rate': resolution_rate,
        'issue_resolution_rate': issue_resolution_rate,
        'testimonial_approval_rate': testimonial_approval_rate,
        'submission_approval_rate': submission_approval_rate,
        'participation_rate': participation_rate,
        'evidence_verification_rate': evidence_verification_rate,
        'budget_labels': budget_labels,
        'budget_values': budget_values,
        'spent_values': spent_values,
    }

    return render(request, 'Reports/system_reports.html', context)


def _system_report_snapshot(include_details=True):
    generated_at = django_timezone.localtime()
    today = django_timezone.localdate()
    projects = list(
        Project.objects.select_related('district', 'category', 'agency')
        .order_by('project_title', 'id')
    )
    if include_details:
        tenders = list(Tender.objects.select_related('project', 'awarded_to').order_by('reference_number'))
        applications = list(
            TenderApplication.objects.select_related('tender').order_by('submitted_at')
        )
        requests = list(GovernmentRequest.objects.order_by('-created_at'))
        issues = list(ReportIssue.objects.select_related('project').order_by('-created_at'))
        milestones = list(Milestone.objects.select_related('project', 'stage').order_by('due_date', 'id'))
        risks = list(ProjectRisk.objects.select_related('project').order_by('-created_at'))
        budgets = list(Budget.objects.select_related('project').order_by('project__project_title', 'fiscal_year'))
        expenses = list(ProjectExpense.objects.select_related('project', 'stage', 'budget').order_by('-date', '-id'))
        payments = list(
            ContractorPaymentRequest.objects.select_related('project', 'contractor')
            .order_by('-created_at')
        )
        submissions = list(CitizenSubmission.objects.select_related('project').order_by('-created_at'))
        evidence = list(
            CitizenEvidence.objects.select_related('project', 'stage').order_by('-created_at')
        )
    else:
        tenders = applications = requests = issues = milestones = risks = []
        budgets = expenses = payments = submissions = evidence = []

    def counts(queryset, field_name, choices):
        totals = dict(
            queryset.values(field_name)
            .annotate(total=Count('pk'))
            .values_list(field_name, 'total')
        )
        return [
            (label, totals.get(value, 0))
            for value, label in choices
        ]

    total_budget = sum((project.project_Budgeting or 0 for project in projects), Decimal('0'))
    total_spent = sum((project.amount_spent or 0 for project in projects), Decimal('0'))
    budget_aggregate = Budget.objects.aggregate(
        allocated=Sum('allocated_amount'),
        spent=Sum('spent_amount'),
    )
    expense_total = ProjectExpense.objects.aggregate(total=Sum('amount'))['total'] or Decimal('0')
    expense_statuses = dict(counts(ContractorPaymentRequest.objects.all(), 'status', ContractorPaymentRequest.STATUS_CHOICES))
    payment_amounts = {
        status: ContractorPaymentRequest.objects.filter(status=status).aggregate(total=Sum('amount'))['total'] or Decimal('0')
        for status, _ in ContractorPaymentRequest.STATUS_CHOICES
    }
    project_statuses = counts(Project.objects.all(), 'project_status', Project.STATUS_CHOICES)
    completion_rate = round(
        (dict(project_statuses).get('Completed', 0) / len(projects) * 100), 1
    ) if projects else 0
    budget_utilization = round(float(total_spent / total_budget * 100), 1) if total_budget else 0
    total_requests = GovernmentRequest.objects.count()
    resolved_requests = GovernmentRequest.objects.filter(status='resolved').count()
    total_issues = ReportIssue.objects.count()
    resolved_issues = ReportIssue.objects.filter(status='resolved').count()
    total_testimonials = Testimonial.objects.count()
    approved_testimonials = Testimonial.objects.filter(is_approved=True).count()
    total_submissions = CitizenSubmission.objects.count()
    approved_submissions = CitizenSubmission.objects.filter(status='approved').count()
    active_participations = Participation.objects.filter(is_active=True).count()
    total_participations = Participation.objects.count()
    verified_evidence = CitizenEvidence.objects.filter(status='verified').count()
    total_users = User.objects.count()
    total_evidence = CitizenEvidence.objects.count()

    def percentage(part, total):
        return f'{round(part / total * 100, 1) if total else 0}%'

    overdue_projects = [
        project for project in projects
        if project.end_date and project.end_date < today
        and project.project_status not in {'completed', 'cancelled'}
    ]
    overdue_project_ids = {project.pk for project in overdue_projects}
    summary = {
        'projects': len(projects),
        'completed': dict(project_statuses).get('Completed', 0),
        'overdue': len(overdue_projects),
        'allocated': total_budget,
        'spent': total_spent,
        'users': User.objects.count(),
        'open_issues': ReportIssue.objects.exclude(status__in=['resolved', 'dismissed']).count(),
        'pending_requests': GovernmentRequest.objects.filter(status='pending').count(),
    }

    sections = [
        ('Project Delivery', [
            ('Total projects', len(projects)),
            *project_statuses,
            ('Overdue active projects', len(overdue_projects)),
            ('Completion rate', f'{completion_rate}%'),
        ]),
        ('Portfolio Finance (KSh)', [
            ('Project budget allocated', total_budget),
            ('Project expenditure recorded', total_spent),
            ('Project budget remaining', total_budget - total_spent),
            ('Portfolio budget utilization', f'{budget_utilization}%'),
            ('Budget records', Budget.objects.count()),
            ('Budget-line allocations', budget_aggregate['allocated'] or Decimal('0')),
            ('Budget-line spending', budget_aggregate['spent'] or Decimal('0')),
            ('Expense records', ProjectExpense.objects.count()),
            ('Expense value', expense_total),
            ('Contractor payment requests', ContractorPaymentRequest.objects.count()),
            *[(f'{status} payment requests', expense_statuses.get(label, 0))
              for status, label in ContractorPaymentRequest.STATUS_CHOICES],
            *[(f'{status} payment value', payment_amounts[status])
              for status, _ in ContractorPaymentRequest.STATUS_CHOICES],
        ]),
        ('Users & Participation', [
            ('Total users', total_users),
            ('Verified users', User.objects.filter(is_verified=True).count()),
            ('Unverified users', User.objects.filter(is_verified=False).count()),
            ('Superusers', User.objects.filter(is_superuser=True).count()),
            ('Citizens', User.objects.filter(role='citizen').count()),
            ('Government officials and staff', User.objects.filter(
                role__in=['official', 'staff', 'admin', 'auditor', 'manager']
            ).count()),
            ('Contractor accounts', User.objects.filter(role='contractor').count()),
            ('Contractor organizations', Contractor.objects.count()),
            ('Active project participations', Participation.objects.filter(is_active=True).count()),
            ('Inactive project participations', Participation.objects.filter(is_active=False).count()),
        ]),
        ('Procurement', [
            ('Total tenders', Tender.objects.count()),
            *counts(Tender.objects.all(), 'status', Tender.STATUS_CHOICES),
            ('Tender applications', TenderApplication.objects.count()),
            *counts(TenderApplication.objects.all(), 'status', TenderApplication.STATUS_CHOICES),
        ]),
        ('Government Requests', [
            ('Total requests', total_requests),
            *counts(GovernmentRequest.objects.all(), 'status', GovernmentRequest.STATUS_CHOICES),
            ('Resolution rate', percentage(resolved_requests, total_requests)),
        ]),
        ('Reported Issues', [
            ('Total reported issues', total_issues),
            *counts(ReportIssue.objects.all(), 'status', ReportIssue.STATUS_CHOICES),
            *counts(ReportIssue.objects.all(), 'severity', ReportIssue.SEVERITY_CHOICES),
            ('Overdue issue responses', ReportIssue.objects.filter(
                response_due_at__lt=generated_at
            ).exclude(status__in=['resolved', 'dismissed']).count()),
            ('Resolution rate', percentage(resolved_issues, total_issues)),
        ]),
        ('Milestones & Stages', [
            ('Total milestones', Milestone.objects.count()),
            *counts(Milestone.objects.all(), 'status', Milestone.STATUS_CHOICES),
            ('Milestones awaiting verification', Milestone.objects.filter(
                verification_status='pending'
            ).count()),
            ('Project stages', ProjectStage.objects.count()),
        ]),
        ('Citizen Engagement', [
            ('Feedback records', Feedback.objects.count()),
            ('Testimonials', total_testimonials),
            ('Approved testimonials', approved_testimonials),
            ('Pending testimonials', total_testimonials - approved_testimonials),
            ('Testimonial approval rate', percentage(approved_testimonials, total_testimonials)),
            ('Comments', Comment.objects.count()),
            ('Flagged comments', Comment.objects.filter(is_flagged=True).count()),
            ('Citizen submissions', total_submissions),
            *counts(CitizenSubmission.objects.all(), 'status', CitizenSubmission.STATUS_CHOICES),
            *counts(CitizenSubmission.objects.all(), 'category', CitizenSubmission.CATEGORY_CHOICES),
            ('Submission approval rate', percentage(approved_submissions, total_submissions)),
            ('Citizen evidence records', total_evidence),
            *counts(CitizenEvidence.objects.all(), 'status', CitizenEvidence.STATUS_CHOICES),
            *counts(CitizenEvidence.objects.all(), 'severity', CitizenEvidence.SEVERITY_CHOICES),
            ('Evidence verification rate', percentage(verified_evidence, total_evidence)),
            ('Active participations', active_participations),
            ('Total participations', total_participations),
            ('Participation rate', percentage(active_participations, total_participations)),
        ]),
        ('Risk & Administration', [
            ('Total project risks', ProjectRisk.objects.count()),
            *counts(ProjectRisk.objects.all(), 'risk_level', ProjectRisk.RISK_LEVELS),
            *counts(ProjectRisk.objects.all(), 'status', ProjectRisk.STATUS_CHOICES),
            ('Media assets', Media.objects.count()),
            ('Audit log records', AuditLog.objects.count()),
            ('Notifications', Notification.objects.count()),
            ('Announcements', Announcement.objects.count()),
            ('Team members', Team.objects.count()),
        ]),
    ]

    project_rows = [
        (
            project.reference_code or f'PRJ-{project.pk}',
            project.project_title or 'Untitled project',
            project.get_project_status_display() if project.project_status else 'Unspecified',
            project.get_priority_display(),
            project.project_location or '',
            project.district.name if project.district_id else '',
            project.agency.name if project.agency_id else project.implementing_agency or '',
            project.category.name if project.category_id else '',
            project.start_date,
            project.end_date,
            project.actual_end_date,
            project.project_Budgeting or Decimal('0'),
            project.amount_spent or Decimal('0'),
            (project.project_Budgeting or Decimal('0')) - (project.amount_spent or Decimal('0')),
            project.budget_utilization,
            'Yes' if project.pk in overdue_project_ids else 'No',
        )
        for project in projects
    ]

    detail_sheets = [
        {
            'title': 'Finance',
            'headers': ['Record type', 'Project', 'Reference / item', 'Category / status', 'Allocated (KSh)', 'Spent (KSh)', 'Amount (KSh)', 'Date / fiscal year'],
            'rows': [
                *[
                    ('Budget line', budget.project.project_title, budget.project.reference_code or f'PRJ-{budget.project_id}',
                     budget.fiscal_year or '', budget.allocated_amount, budget.spent_amount, None,
                     budget.last_updated.date() if budget.last_updated else None)
                    for budget in budgets
                ],
                *[
                    ('Expense', expense.project.project_title if expense.project_id else '',
                     expense.title or '', expense.get_category_display() if expense.category else '',
                     None, None, expense.amount, expense.date)
                    for expense in expenses
                ],
                *[
                    ('Contractor payment', payment.project.project_title,
                     payment.invoice_number or payment.title, payment.get_status_display(),
                     None, None, payment.amount, payment.created_at.date() if payment.created_at else None)
                    for payment in payments
                ],
            ],
        },
        {
            'title': 'Tenders',
            'headers': ['Reference', 'Tender', 'Project', 'Method', 'Status', 'Estimated budget (KSh)', 'Awarded contractor', 'Award amount (KSh)', 'Opening date', 'Closing date', 'Award date'],
            'rows': [
                (
                    tender.reference_number or '', tender.title or '',
                    tender.project.project_title if tender.project_id else '',
                    tender.get_procurement_method_display(), tender.get_status_display(),
                    tender.estimated_budget, tender.awarded_to.company if tender.awarded_to_id else '',
                    tender.award_amount, tender.opening_date, tender.closing_date, tender.award_date,
                )
                for tender in tenders
            ],
        },
        {
            'title': 'Applications',
            'headers': ['Tender reference', 'Tender', 'Company', 'Status', 'Bid amount (KSh)', 'Technical score', 'Financial score', 'Total score', 'Submitted'],
            'rows': [
                (
                    application.tender.reference_number if application.tender_id else '',
                    application.tender.title if application.tender_id else '',
                    application.company_name or '',
                    application.get_status_display(), application.bid_amount,
                    application.technical_score, application.financial_score,
                    application.total_score, application.submitted_at,
                )
                for application in applications
            ],
        },
        {
            'title': 'Requests',
            'headers': ['Reference', 'Title', 'Category', 'Priority', 'Status', 'Location', 'Created', 'Updated'],
            'rows': [
                (
                    item.reference_no or '', item.title, item.get_category_display(),
                    item.get_priority_display(), item.get_status_display(), item.location,
                    item.created_at, item.updated_at,
                )
                for item in requests
            ],
        },
        {
            'title': 'Reported Issues',
            'headers': ['Issue', 'Project', 'Severity', 'Status', 'Response due', 'Response overdue', 'Created', 'Updated'],
            'rows': [
                (
                    item.title or f'Issue #{item.pk}', item.project.project_title,
                    item.get_severity_display(), item.get_status_display(), item.response_due_at,
                    'Yes' if item.is_response_overdue else 'No', item.created_at, item.updated_at,
                )
                for item in issues
            ],
        },
        {
            'title': 'Milestones',
            'headers': ['Project', 'Milestone', 'Stage', 'Status', 'Progress', 'Verification', 'Due date', 'Completed date'],
            'rows': [
                (
                    item.project.project_title, item.title,
                    item.stage.stage_name if item.stage_id else '',
                    item.get_status_display(), item.progress_percentage,
                    item.get_verification_status_display(), item.due_date, item.completion_date,
                )
                for item in milestones
            ],
        },
        {
            'title': 'Risks',
            'headers': ['Project', 'Risk description', 'Level', 'Likelihood', 'Impact', 'Status', 'Mitigation plan', 'Created', 'Updated'],
            'rows': [
                (
                    item.project.project_title, item.risk_description or '',
                    item.get_risk_level_display(), item.get_likelihood_display() if item.likelihood else '',
                    item.get_impact_rating_display() if item.impact_rating else '',
                    item.get_status_display(), item.mitigation_plan or '', item.created_at, item.updated_at,
                )
                for item in risks
            ],
        },
        {
            'title': 'Citizen Submissions',
            'headers': ['Title', 'Category', 'Status', 'Project', 'Created', 'Updated'],
            'rows': [
                (
                    item.title, item.get_category_display(), item.get_status_display(),
                    item.project.project_title if item.project_id else '', item.created_at, item.updated_at,
                )
                for item in submissions
            ],
        },
        {
            'title': 'Citizen Evidence',
            'headers': ['Title', 'Project', 'Stage', 'Category', 'Severity', 'Status', 'Observed date', 'Created'],
            'rows': [
                (
                    item.title, item.project.project_title, item.stage.stage_name,
                    item.get_category_display(), item.get_severity_display(),
                    item.get_status_display(), item.observed_at, item.created_at,
                )
                for item in evidence
            ],
        },
    ] if include_details else []
    return {
        'generated_at': generated_at,
        'sections': sections,
        'projects': projects,
        'project_rows': project_rows,
        'detail_sheets': detail_sheets,
        'overdue_projects': overdue_projects,
        'overdue_project_ids': overdue_project_ids,
        'summary': summary,
    }


def _report_pdf_page(canvas, document):
    canvas.saveState()
    width, _ = landscape(A4)
    canvas.setStrokeColor(colors.HexColor('#dce7e1'))
    canvas.line(28, 29, width - 28, 29)
    canvas.setFont('Helvetica', 8)
    canvas.setFillColor(colors.HexColor('#64756d'))
    canvas.drawString(30, 17, 'GovTracker | Official system report')
    canvas.drawRightString(width - 30, 17, f'Page {document.page}')
    canvas.restoreState()


def _report_pdf_table(rows, widths, *, repeat_rows=1, font_size=7):
    table = Table(rows, colWidths=widths, repeatRows=repeat_rows, hAlign='LEFT')
    table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, 0), colors.HexColor('#174b3a')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, -1), font_size),
        ('LEADING', (0, 0), (-1, -1), font_size + 2),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('ROWBACKGROUNDS', (0, 1), (-1, -1), [colors.white, colors.HexColor('#f2f7f4')]),
        ('GRID', (0, 0), (-1, -1), 0.35, colors.HexColor('#dce7e1')),
        ('LEFTPADDING', (0, 0), (-1, -1), 5),
        ('RIGHTPADDING', (0, 0), (-1, -1), 5),
        ('TOPPADDING', (0, 0), (-1, -1), 5),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 5),
    ]))
    return table


def _report_paragraph(value, style):
    return Paragraph(xml_escape(str(value)), style)


@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def export_pdf(request):
    snapshot = _system_report_snapshot()
    response = HttpResponse(content_type='application/pdf')
    response['Content-Disposition'] = 'attachment; filename="govtracker_system_report.pdf"'
    page_size = landscape(A4)
    document = SimpleDocTemplate(
        response, pagesize=page_size,
        leftMargin=30, rightMargin=30, topMargin=36, bottomMargin=42,
        title='GovTracker Comprehensive System Report',
        author='GovTracker',
    )
    styles = getSampleStyleSheet()
    styles.add(ParagraphStyle(
        name='ReportCoverTitle', parent=styles['Title'],
        fontName='Helvetica-Bold', fontSize=22, leading=27,
        textColor=colors.HexColor('#173f34'), alignment=TA_CENTER, spaceAfter=8,
    ))
    styles.add(ParagraphStyle(
        name='ReportSubtitle', parent=styles['Normal'], fontSize=9,
        leading=13, textColor=colors.HexColor('#64756d'), alignment=TA_CENTER,
    ))
    styles.add(ParagraphStyle(
        name='ReportSection', parent=styles['Heading2'],
        fontName='Helvetica-Bold', fontSize=13, leading=17,
        textColor=colors.HexColor('#174b3a'), spaceBefore=12, spaceAfter=7,
    ))
    styles.add(ParagraphStyle(
        name='ReportCell', parent=styles['BodyText'], fontSize=6.5,
        leading=8, wordWrap='CJK',
    ))
    styles.add(ParagraphStyle(
        name='ReportHeaderCell', parent=styles['BodyText'],
        fontName='Helvetica-Bold', fontSize=6.5, leading=8,
        textColor=colors.white, wordWrap='CJK',
    ))
    story = [
        Paragraph('GovTracker Comprehensive System Report', styles['ReportCoverTitle']),
        Paragraph(
            f'Official reporting snapshot &bull; Generated {snapshot["generated_at"].strftime("%d %B %Y at %H:%M %Z")}',
            styles['ReportSubtitle'],
        ),
        Spacer(1, 17),
    ]
    project_count = len(snapshot['projects'])
    total_budget = sum((project.project_Budgeting or 0 for project in snapshot['projects']), Decimal('0'))
    total_spent = sum((project.amount_spent or 0 for project in snapshot['projects']), Decimal('0'))
    summary_cards = [
        ['PROJECTS', 'COMPLETED', 'OVERDUE ACTIVE', 'BUDGET ALLOCATED', 'SPENT TO DATE'],
        [
            str(project_count),
            str(dict(snapshot['sections'][0][1]).get('Completed', 0)),
            str(len(snapshot['overdue_projects'])),
            f'KSh {total_budget:,.0f}',
            f'KSh {total_spent:,.0f}',
        ],
    ]
    card_table = Table(summary_cards, colWidths=[(page_size[0] - 60) / 5] * 5)
    card_table.setStyle(TableStyle([
        ('BACKGROUND', (0, 0), (-1, -1), colors.HexColor('#edf5f0')),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.HexColor('#557266')),
        ('TEXTCOLOR', (0, 1), (-1, 1), colors.HexColor('#173f34')),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTNAME', (0, 1), (-1, 1), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 7),
        ('FONTSIZE', (0, 1), (-1, 1), 11),
        ('ALIGN', (0, 0), (-1, -1), 'CENTER'),
        ('VALIGN', (0, 0), (-1, -1), 'MIDDLE'),
        ('BOX', (0, 0), (-1, -1), 0.6, colors.HexColor('#dce7e1')),
        ('INNERGRID', (0, 0), (-1, -1), 0.4, colors.HexColor('#dce7e1')),
        ('TOPPADDING', (0, 0), (-1, -1), 9),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 9),
    ]))
    story.append(card_table)
    story.append(Paragraph('Executive Summary', styles['ReportSection']))
    summary_rows = [[
        _report_paragraph('AREA', styles['ReportHeaderCell']),
        _report_paragraph('MEASURE', styles['ReportHeaderCell']),
        _report_paragraph('RESULT', styles['ReportHeaderCell']),
    ]]
    for section, metrics in snapshot['sections']:
        for label, value in metrics:
            if isinstance(value, Decimal):
                value = f'KSh {value:,.2f}'
            summary_rows.append([
                _report_paragraph(section, styles['ReportCell']),
                _report_paragraph(label, styles['ReportCell']),
                _report_paragraph(value, styles['ReportCell']),
            ])
    story.append(_report_pdf_table(
        summary_rows, [145, page_size[0] - 60 - 145 - 120, 120],
        font_size=7,
    ))

    story.append(PageBreak())
    story.append(Paragraph('Complete Project Register', styles['ReportSection']))
    story.append(Paragraph(
        'All projects are included. Financial values are in Kenyan shillings (KSh); overdue indicates an active project past its target end date.',
        styles['ReportSubtitle'],
    ))
    project_headers = [
        'Reference', 'Project', 'Status', 'Priority', 'Location / district',
        'Implementing agency', 'Category', 'Start', 'Target end', 'Actual end',
        'Budget (KSh)', 'Spent (KSh)', 'Overdue',
    ]
    report_cell = styles['ReportCell']
    report_header = styles['ReportHeaderCell']
    project_table_rows = [[
        _report_paragraph(label, report_header) for label in project_headers
    ]]
    for project in snapshot['projects']:
        project_table_rows.append([
            _report_paragraph(project.reference_code or f'PRJ-{project.pk}', report_cell),
            _report_paragraph(project.project_title or 'Untitled project', report_cell),
            _report_paragraph(project.get_project_status_display() if project.project_status else 'Unspecified', report_cell),
            _report_paragraph(project.get_priority_display(), report_cell),
            _report_paragraph(
                ' / '.join(filter(None, [
                    project.project_location or '',
                    project.district.name if project.district_id else '',
                ])),
                report_cell,
            ),
            _report_paragraph(
                project.agency.name if project.agency_id else project.implementing_agency or '',
                report_cell,
            ),
            _report_paragraph(project.category.name if project.category_id else '', report_cell),
            _report_paragraph(project.start_date.isoformat() if project.start_date else '—', report_cell),
            _report_paragraph(project.end_date.isoformat() if project.end_date else '—', report_cell),
            _report_paragraph(project.actual_end_date.isoformat() if project.actual_end_date else '—', report_cell),
            _report_paragraph(f'{project.project_Budgeting or 0:,.0f}', report_cell),
            _report_paragraph(f'{project.amount_spent or 0:,.0f}', report_cell),
            _report_paragraph('Yes' if project.pk in snapshot['overdue_project_ids'] else 'No', report_cell),
        ])
    widths = [45, 108, 48, 38, 75, 85, 45, 39, 39, 39, 65, 65, 40]
    story.append(_report_pdf_table(project_table_rows, widths, font_size=6))
    document.build(story, onFirstPage=_report_pdf_page, onLaterPages=_report_pdf_page)
    return response


@login_required(login_url='login')
@role_required(*OFFICER_ROLES)
def export_excel(request):
    if Workbook is None:
        return HttpResponse('Excel export is unavailable. Install openpyxl.', status=503)
    snapshot = _system_report_snapshot()
    wb = Workbook()
    wb.remove(wb.active)
    wb.properties.title = 'GovTracker Comprehensive System Report'
    wb.properties.creator = 'GovTracker'
    title_fill = PatternFill('solid', fgColor='174B3A')
    header_fill = PatternFill('solid', fgColor='EAF3EE')
    white_font = Font(name='Aptos Display', size=16, bold=True, color='FFFFFF')
    header_font = Font(name='Aptos', size=10, bold=True, color='174B3A')
    body_font = Font(name='Aptos', size=10, color='263C34')
    thin_border = Border(bottom=Side(style='thin', color='DCE7E1'))

    def add_sheet(title, headers, rows, widths):
        sheet = wb.create_sheet(title=title)
        sheet.merge_cells(start_row=1, start_column=1, end_row=1, end_column=len(headers))
        heading = sheet.cell(1, 1, f'GovTracker | {title}')
        heading.fill = title_fill
        heading.font = white_font
        heading.alignment = Alignment(vertical='center')
        sheet.row_dimensions[1].height = 30
        sheet.merge_cells(start_row=2, start_column=1, end_row=2, end_column=len(headers))
        generated = sheet.cell(2, 1, f'Generated {snapshot["generated_at"].strftime("%d %B %Y, %H:%M %Z")}')
        generated.font = Font(name='Aptos', size=9, italic=True, color='64756D')
        for column, label in enumerate(headers, start=1):
            cell = sheet.cell(4, column, label)
            cell.fill = header_fill
            cell.font = header_font
            cell.alignment = Alignment(wrap_text=True, vertical='center')
            cell.border = thin_border
        sheet.row_dimensions[4].height = 30
        for row_number, values in enumerate(rows, start=5):
            for column, value in enumerate(values, start=1):
                if isinstance(value, datetime) and django_timezone.is_aware(value):
                    value = django_timezone.localtime(value).replace(tzinfo=None)
                cell = sheet.cell(row_number, column, value)
                cell.font = body_font
                cell.alignment = Alignment(vertical='top', wrap_text=True)
                cell.border = thin_border
                label = headers[column - 1].lower()
                if isinstance(value, Decimal) or (
                    isinstance(value, (int, float)) and any(
                        key in label for key in ('amount', 'budget', 'spent', 'value')
                    )
                ):
                    cell.number_format = '#,##0.00;[Red]-#,##0.00'
                elif isinstance(value, datetime):
                    cell.number_format = 'dd mmm yyyy hh:mm'
                elif isinstance(value, date):
                    cell.number_format = 'dd mmm yyyy'
                elif isinstance(value, (int, float)) and 'score' in label:
                    cell.number_format = '0.0'
        if rows:
            sheet.auto_filter.ref = f'A4:{sheet.cell(4, len(headers)).column_letter}{4 + len(rows)}'
        sheet.freeze_panes = 'A5'
        for column, width in enumerate(widths, start=1):
            sheet.column_dimensions[sheet.cell(4, column).column_letter].width = width
        sheet.sheet_view.showGridLines = False
        return sheet

    summary_rows = [
        (section, metric, value)
        for section, metrics in snapshot['sections']
        for metric, value in metrics
    ]
    add_sheet(
        'Executive Summary',
        ['Area', 'Measure', 'Result'],
        summary_rows,
        [32, 42, 24],
    )
    add_sheet(
        'Project Register',
        [
            'Reference', 'Project', 'Status', 'Priority', 'Location', 'District',
            'Implementing agency', 'Category', 'Start date', 'Target end date',
            'Actual end date', 'Budget (KSh)', 'Spent (KSh)', 'Remaining (KSh)',
            'Budget utilization (%)', 'Overdue',
        ],
        snapshot['project_rows'],
        [19, 34, 18, 14, 24, 20, 28, 20, 15, 17, 16, 20, 20, 20, 22, 12],
    )
    for sheet_data in snapshot['detail_sheets']:
        add_sheet(sheet_data['title'], sheet_data['headers'], sheet_data['rows'], [22] * len(sheet_data['headers']))

    response = HttpResponse(
        content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    )
    response['Content-Disposition'] = 'attachment; filename="govtracker_system_report.xlsx"'

    wb.save(response)
    return response

def _contractor_status_choices(project):
    """Statuses a contractor can report; completion requires closed deliverables."""
    allowed = {'ongoing', 'delayed', 'stalled', 'suspended'}
    if project.project_status == 'draft':
        allowed.add('draft')
    if project.project_status in {'draft', 'upcoming'}:
        allowed.add('upcoming')
    milestones = project.milestones.all()
    if milestones.exists():
        completion_ready = not milestones.exclude(status='completed').exists()
    else:
        stages = project.stages.all()
        completion_ready = stages.exists() and not stages.exclude(status='completed').exists()
    if completion_ready:
        allowed.add('completed')
    return [choice for choice in Project.STATUS_CHOICES if choice[0] in allowed]


@login_required(login_url='login')
def project_tracking(request, pk):
    """Full end-to-end tracking for one project: every status change, progress
    report, stage report and update on a single chronological timeline, so any
    authenticated user can follow the project from its initial point to the
    end (completed or cancelled). Only the assigned contractor can post updates."""
    from datetime import datetime, time as _time

    def _to_datetime(value):
        """Normalise date-only values to timezone-aware datetimes so the
        template's time format specifiers and the timeline sort work for
        every event type (updates/expenses use plain dates)."""
        if value is None:
            return value
        if isinstance(value, datetime):
            return timezone.make_aware(value) if timezone.is_naive(value) else value
        return datetime.combine(value, _time.min, tzinfo=timezone.utc)

    project = get_object_or_404(
        Project.objects.select_related('district', 'category', 'project_division'), id=pk
    )

    can_respond = (
        request.user.role == 'contractor'
        and contractor_assigned_to_project(request.user, project)
        and project.project_status not in ('completed', 'cancelled')
    )
    contractor_status_choices = _contractor_status_choices(project)

    def response_redirect():
        if request.POST.get('return_to') == 'contractor_workspace' and can_respond:
            return redirect('contractor_project_works', pk=project.id)
        return redirect('project_tracking', pk=project.id)

    # ── Assigned contractor status response (POST) ───────────────────────
    if request.method == 'POST':
        if not can_respond:
            return HttpResponseForbidden(
                'Only the contractor assigned to this project can post status responses.'
            )
        new_status = (request.POST.get('new_status') or '').strip()
        note = (request.POST.get('note') or '').strip()
        raw_progress = request.POST.get('progress_percentage', '').strip()
        allowed = {value for value, _label in contractor_status_choices}
        if new_status and new_status not in allowed:
            messages.error(request, 'Choose a valid project status.')
            return response_redirect()
        if len(note) > 255:
            messages.error(request, 'Tracking notes must be 255 characters or fewer.')
            return response_redirect()
        if new_status and new_status != project.project_status and not note:
            messages.error(request, 'Add a short note explaining the status update.')
            return response_redirect()
        if not new_status and not raw_progress and not note:
            messages.error(request, 'Provide a status, progress percentage, or tracking note.')
            return response_redirect()
        if new_status == project.project_status and not raw_progress and not note:
            messages.error(request, 'The selected status is already current.')
            return response_redirect()

        progress_value = None
        if raw_progress:
            try:
                progress_value = int(raw_progress)
            except ValueError:
                messages.error(request, 'Progress must be a whole number from 0 to 100.')
                return response_redirect()
            if not 0 <= progress_value <= 100:
                messages.error(request, 'Progress must be between 0 and 100.')
                return response_redirect()

        status_changed = False
        if new_status and new_status != project.project_status:
            if not is_forward_transition(project.project_status, new_status):
                messages.error(request, 'Project tracking status can only move forward.')
                return response_redirect()
            old_status = project.project_status
            status_changed = apply_status_change(
                project, new_status, actor=request.user, source='assignee'
            )
            if note:
                project.status_history.filter(
                    changed_by=request.user,
                    from_status=old_status,
                    to_status=new_status,
                ).order_by('-changed_at').update(note=note)

        if progress_value is not None:
            if not note and progress_value == 100:
                progress_description = 'Project work reported as complete.'
            else:
                progress_description = note or f'Progress reported as {progress_value}%.'
            ProgressUpdate.objects.create(
                project=project,
                reported_by=request.user,
                description=progress_description,
                progress_percentage=progress_value,
            )
            refresh_project_status(project, actor=request.user, source='auto')
        elif note and not status_changed:
            latest_progress = project.progress_updates.order_by('-date_reported').first()
            progress_value = latest_progress.progress_percentage if latest_progress else 0
            ProgressUpdate.objects.create(
                project=project,
                reported_by=request.user,
                description=note,
                progress_percentage=progress_value,
            )
        project.refresh_from_db()
        messages.success(request, f'Tracking updated — project is now "{project.get_project_status_display()}".')
        return response_redirect()

    stages = project.stages.order_by('order')
    stage_progress = project.stages.aggregate(v=Avg('progress_percentage'))['v']
    latest_progress = project.progress_updates.order_by('-date_reported').first()
    overall_progress = (
        latest_progress.progress_percentage
        if latest_progress else round(stage_progress or 0)
    )
    if request.GET.get('format') == 'json' and request.GET.get('summary') == '1':
        response = JsonResponse({
            'status': project.project_status,
            'status_label': project.get_project_status_display(),
            'overall_progress': overall_progress,
        })
        response['Cache-Control'] = 'no-store'
        return response

    # ── Build the unified timeline (newest first) ────────────────────────
    events = []
    for h in project.status_history.all():
        events.append({
            'type': 'status',
            'date': h.changed_at,
            'from_status': h.from_status,
            'to_status': h.to_status,
            'source': h.source,
            'note': h.note,
            'actor': h.changed_by,
            'text': f'Status changed from "{h.from_status or "—"}" to "{h.to_status}" ({h.source}).',
        })
    for r in project.progress_updates.all()[:200]:
        events.append({
            'type': 'progress',
            'date': r.date_reported,
            'progress': r.progress_percentage,
            'actor': r.reported_by,
            'text': r.description,
        })
    for r in project.reports.all()[:200]:
        events.append({
            'type': 'stage_report',
            'date': r.created_at,
            'progress': r.progress_percentage,
            'actor': r.reported_by,
            'photo': r.photo,
            'text': f'{(r.stage_description or (r.stage.stage_name if r.stage_id else "")) or "Stage report"}: {r.description}',
        })
    for u in project.updates.all()[:100]:
        events.append({
            'type': 'update',
            'date': _to_datetime(u.update_date),
            'actor': u.posted_by,
            'text': f'{u.title}: {u.description}',
        })
    for inspection in project.inspections.select_related('inspected_by', 'stage').all():
        events.append({
            'type': 'inspection',
            'date': inspection.inspected_at,
            'actor': inspection.inspected_by,
            'text': f'Independent site inspection: {inspection.get_outcome_display()}. {inspection.findings}',
        })
    for change in project.change_requests.filter(status='approved').select_related('reviewed_by'):
        if change.reviewed_at:
            events.append({
                'type': 'change',
                'date': change.reviewed_at,
                'actor': change.reviewed_by,
                'text': f'Project plan change approved: {change.reason}',
            })
    events.sort(key=lambda e: e['date'], reverse=True)

    if request.GET.get('format') == 'json':
        json_events = []
        for event in events:
            json_event = {
                'type': event['type'],
                'date': event['date'].isoformat(),
                'actor': (
                    event['actor'].full_name or event['actor'].username
                    if event['actor'] else ''
                ),
                'text': event['text'],
            }
            for key in ('from_status', 'to_status', 'source', 'progress', 'note'):
                if key in event:
                    json_event[key] = event[key]
            if event.get('photo'):
                json_event['photo'] = event['photo'].url
            json_events.append(json_event)
        response = JsonResponse({
            'status': project.project_status,
            'status_label': project.get_project_status_display(),
            'overall_progress': overall_progress,
            'events': json_events,
        })
        response['Cache-Control'] = 'no-store'
        return response

    context = {
        'project': project,
        'events': events,
        'stages': stages,
        'can_respond': can_respond,
        'contractor_status_choices': contractor_status_choices,
        'can_report_completion': any(value == 'completed' for value, _label in contractor_status_choices),
        'status_progress': _status_progress_context(project),
        'overall_progress': overall_progress,
        'inspections': project.inspections.select_related('stage', 'inspected_by').all(),
        'inspection_points': [
            {
                'latitude': float(inspection.latitude),
                'longitude': float(inspection.longitude),
                'outcome': inspection.get_outcome_display(),
                'date': inspection.inspected_at.strftime('%Y-%m-%d'),
            }
            for inspection in project.inspections.exclude(latitude__isnull=True).exclude(longitude__isnull=True)
        ],
        'baseline': ProjectBaseline.objects.filter(project=project).first(),
        'awarded_tenders': project.tenders.filter(status='awarded').order_by('award_date', 'created_at'),
        'approved_schedule_changes': project.change_requests.filter(
            status='approved',
        ).exclude(
            proposed_start_date__isnull=True,
            proposed_end_date__isnull=True,
        ).select_related('reviewed_by').order_by('-reviewed_at', '-requested_at'),
    }
    return render(request, 'project_tracking.html', context)


def project_tracking_public(request, pk):
    """Public end-to-end tracking timeline for citizens — no login required.
    Shows the complete project history from registration to current status."""
    from datetime import datetime, time as _time

    def _to_datetime(value):
        """Normalise date-only values to timezone-aware datetimes so the
        template's time format specifiers and the timeline sort work for
        every event type (updates/expenses use plain dates)."""
        if value is None:
            return value
        if isinstance(value, datetime):
            return timezone.make_aware(value) if timezone.is_naive(value) else value
        return datetime.combine(value, _time.min, tzinfo=timezone.utc)

    project = get_object_or_404(
        Project.objects.select_related('district', 'category', 'agency', 'project_division'), id=pk
    )

    # Only show public projects, or all if staff
    if not project.is_public and not (request.user.is_authenticated and (request.user.is_superuser or request.user.role in OFFICER_ROLES)):
        return HttpResponseForbidden('This project is not publicly visible.')

    stages = project.stages.order_by('order')
    stage_progress = project.stages.aggregate(v=Avg('progress_percentage'))['v']
    latest_progress = project.progress_updates.order_by('-date_reported').first()
    overall_progress = (
        latest_progress.progress_percentage
        if latest_progress else round(stage_progress or 0)
    )

    # ── Computed metrics the template renders (kept on the view so the public
    # page never depends on a model property that could drift from the expense
    # sum — see the budget fields note in the audit section). ──────────────
    total_spent = float(project.expenses.aggregate(s=Sum('amount'))['s'] or 0)
    total_budget = float(project.project_Budgeting or 0)
    budget_utilization = round((total_spent / total_budget) * 100, 1) if total_budget else 0.0
    stages_completed_count = stages.filter(status='completed').count()
    current_stage = stages.filter(is_current=True).first() or (
        stages.exclude(status='not_started').order_by('-order').first()
    ) or None
    months_on_site = 0
    anchor = project.start_date or project.created_at
    if anchor:
        today = timezone.now().date()
        anchor_date = anchor.date() if hasattr(anchor, 'date') else anchor
        months_on_site = max(0, (today.year - anchor_date.year) * 12 + (today.month - anchor_date.month))

    # Build unified timeline (newest first)
    events = []
    for h in project.status_history.all():
        events.append({
            'type': 'status',
            'date': h.changed_at,
            'from_status': h.from_status,
            'to_status': h.to_status,
            'source': h.source,
            'note': h.note,
            'actor': h.changed_by,
            'text': f'Status changed from "{h.from_status or "—"}" to "{h.to_status}" ({h.source}).',
        })
    for r in project.progress_updates.all()[:200]:
        events.append({
            'type': 'progress',
            'date': r.date_reported,
            'progress': r.progress_percentage,
            'actor': r.reported_by,
            'text': r.description,
        })
    for r in project.reports.all()[:200]:
        events.append({
            'type': 'stage_report',
            'date': r.created_at,
            'progress': r.progress_percentage,
            'actor': r.reported_by,
            'photo': r.photo,
            'text': f'{(r.stage_description or (r.stage.stage_name if r.stage_id else "")) or "Stage report"}: {r.description}',
        })
    for u in project.updates.all()[:100]:
        events.append({
            'type': 'update',
            'date': _to_datetime(u.update_date),
            'actor': u.posted_by,
            'text': u.description,
        })
    for e in project.expenses.all()[:50]:
        events.append({
            'type': 'expense',
            'date': _to_datetime(e.date),
            'actor': e.recorded_by,
            'text': f'Expense: {e.title} — KES {e.amount} ({e.category})',
        })
    for inspection in project.inspections.select_related('inspected_by', 'stage').all():
        events.append({
            'type': 'inspection',
            'date': inspection.inspected_at,
            'actor': inspection.inspected_by,
            'text': f'Independent site inspection: {inspection.get_outcome_display()}. {inspection.findings}',
        })
    for change in project.change_requests.filter(status='approved').select_related('reviewed_by'):
        if change.reviewed_at:
            events.append({
                'type': 'change',
                'date': change.reviewed_at,
                'actor': change.reviewed_by,
                'text': f'Project plan change approved: {change.reason}',
            })

    events.sort(key=lambda e: e['date'], reverse=True)

    # JSON endpoint for live refresh (public)
    if request.GET.get('format') == 'json':
        json_events = []
        for event in events:
            json_event = {
                'type': event['type'],
                'date': event['date'].isoformat(),
                'actor': (
                    event['actor'].full_name or event['actor'].username
                    if event['actor'] else ''
                ),
                'text': event['text'],
            }
            for key in ('from_status', 'to_status', 'source', 'progress', 'note'):
                if key in event:
                    json_event[key] = event[key]
            if event.get('photo'):
                json_event['photo'] = event['photo'].url
            json_events.append(json_event)
        response = JsonResponse({
            'status': project.project_status,
            'status_label': project.get_project_status_display(),
            'overall_progress': overall_progress,
            'events': json_events,
        })
        response['Cache-Control'] = 'no-store'
        return response

    context = {
        'project': project,
        'stages': stages,
        'overall_progress': overall_progress,
        'latest_progress': latest_progress,
        'events': events,
        'can_respond': False,
        'total_budget': total_budget,
        'total_spent': total_spent,
        'budget_utilization': budget_utilization,
        'current_stage': current_stage,
        'stages_completed_count': stages_completed_count,
        'months_on_site': months_on_site,
        'inspections': project.inspections.select_related('stage', 'inspected_by').all(),
        'inspection_points': [
            {
                'latitude': float(inspection.latitude),
                'longitude': float(inspection.longitude),
                'outcome': inspection.get_outcome_display(),
                'date': inspection.inspected_at.strftime('%Y-%m-%d'),
            }
            for inspection in project.inspections.exclude(latitude__isnull=True).exclude(longitude__isnull=True)
        ],
        'baseline': ProjectBaseline.objects.filter(project=project).first(),
        'awarded_tenders': project.tenders.filter(status='awarded').order_by('award_date', 'created_at'),
        'approved_schedule_changes': project.change_requests.filter(
            status='approved',
        ).exclude(
            proposed_start_date__isnull=True,
            proposed_end_date__isnull=True,
        ).select_related('reviewed_by').order_by('-reviewed_at', '-requested_at'),
    }
    return render(request, 'project_tracking_public.html', context)
