import os
from pathlib import PurePosixPath

import cloudinary
import cloudinary.uploader

from django.core.files.uploadedfile import UploadedFile
from cloudinary_storage.storage import MediaCloudinaryStorage, RESOURCE_TYPES


class GovTrackerCloudinaryStorage(MediaCloudinaryStorage):
    """Cloudinary storage for all GovTracker media and documents."""

    IMAGE_EXTENSIONS = {
        ".jpg", ".jpeg", ".png", ".gif", ".webp",
        ".bmp", ".tif", ".tiff", ".svg", ".avif", ".heic",
    }

    VIDEO_EXTENSIONS = {
        ".mp4", ".mov", ".avi", ".mkv", ".webm",
        ".mpeg", ".mpg", ".3gp", ".m4v", ".ogv",
        ".mp3", ".wav", ".aac", ".ogg", ".m4a", ".flac",
    }

    def _get_resource_type(self, name):
        extension = PurePosixPath(name.lower()).suffix

        if extension in self.IMAGE_EXTENSIONS:
            return RESOURCE_TYPES["IMAGE"]

        if extension in self.VIDEO_EXTENSIONS:
            return RESOURCE_TYPES["VIDEO"]

        return RESOURCE_TYPES["RAW"]

    def _upload(self, name, content):
        resource_type = self._get_resource_type(name)
        folder = os.path.dirname(name)
        filename = os.path.basename(name)

        options = {
            "resource_type": resource_type,
            "tags": self.TAG,
            "use_filename": True,
            "unique_filename": True,
        }

        if folder:
            options["folder"] = folder

        if resource_type == RESOURCE_TYPES["RAW"]:
            options["public_id"] = filename
        else:
            options["public_id"] = os.path.splitext(filename)[0]

        # Return the complete response dictionary.
        return cloudinary.uploader.upload(content, **options)

    def _save(self, name, content):
        name = self._normalise_name(name)
        name = self._prepend_prefix(name)
        content = UploadedFile(content, name)

        response = self._upload(name, content)

        resource_type = self._get_resource_type(name)
        public_id = response["public_id"]

        if resource_type in (
            RESOURCE_TYPES["IMAGE"],
            RESOURCE_TYPES["VIDEO"],
        ):
            file_format = response.get("format")
            if file_format:
                return f"{public_id}.{file_format}"

        return public_id

    def _get_url(self, name):
        name = self._prepend_prefix(name)
        resource_type = self._get_resource_type(name)

        if resource_type == RESOURCE_TYPES["RAW"]:
            return cloudinary.CloudinaryResource(
                name,
                default_resource_type=resource_type,
            ).url

        public_id, extension = os.path.splitext(name)

        return cloudinary.CloudinaryResource(
            public_id,
            format=extension.lstrip(".") or None,
            default_resource_type=resource_type,
        ).url

    def delete(self, name):
        name = self._prepend_prefix(name)
        resource_type = self._get_resource_type(name)

        if resource_type != RESOURCE_TYPES["RAW"]:
            name = os.path.splitext(name)[0]

        response = cloudinary.uploader.destroy(
            name,
            invalidate=True,
            resource_type=resource_type,
        )

        return response["result"] == "ok"
