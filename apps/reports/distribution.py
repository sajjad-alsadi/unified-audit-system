import secrets
from io import BytesIO

from apps.accounts.crypto import decrypt_secret, encrypt_secret
from apps.reports.models import ReportDistribution


class InvalidSourcePdfError(Exception):
    """ملف النسخة المخزَّن ليس PDF صالحاً (فارغ أو تالف): يُرفض التنزيل مغلقاً بدل خطأ 500."""


def generate_distribution_password():
    return secrets.token_urlsafe(12)


def protect_pdf(source_bytes, password):
    import secrets as _secrets

    import pikepdf

    owner_password = _secrets.token_urlsafe(32)
    recipient_permissions = pikepdf.Permissions(
        accessibility=True,
        extract=True,
        print_lowres=True,
        print_highres=True,
        modify_annotation=False,
        modify_assembly=False,
        modify_form=False,
        modify_other=False,
    )
    output = BytesIO()
    try:
        with pikepdf.open(BytesIO(source_bytes)) as pdf:
            pdf.save(
                output,
                encryption=pikepdf.Encryption(
                    user=password,
                    owner=owner_password,
                    R=6,
                    allow=recipient_permissions,
                ),
            )
    except pikepdf.PdfError as exc:
        raise InvalidSourcePdfError(type(exc).__name__) from exc
    return output.getvalue()


def create_distribution(version, recipient_entity, distributed_on, channel, created_by):
    password = generate_distribution_password()
    distribution = ReportDistribution.objects.create(
        version=version,
        recipient_entity=recipient_entity,
        distributed_on=distributed_on,
        channel=channel,
        distribution_password_encrypted=encrypt_secret(password),
        created_by=created_by,
    )
    return distribution, password


def distribution_password(distribution):
    return decrypt_secret(distribution.distribution_password_encrypted)
