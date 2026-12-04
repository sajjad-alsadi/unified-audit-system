import os
import uuid


def evidence_upload_to(instance, filename):
    extension = os.path.splitext(filename)[1].lower()[:16]
    return f"evidence/{instance.workpaper_id}/{uuid.uuid4().hex}{extension}"
