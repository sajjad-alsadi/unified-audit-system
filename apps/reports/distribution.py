import secrets
from io import BytesIO

from apps.accounts.crypto import decrypt_secret
from apps.accounts.crypto import encrypt_secret
from apps.reports.models import ReportDistribution


def generate_distribution_password():
    return secrets.token_urlsafe(12)


def protect_pdf(source_bytes, password):
    import pikepdf

    output = BytesIO()
    with pikepdf.open(BytesIO(source_bytes)) as pdf:
        pdf.save(
            output,
            encryption=pikepdf.Encryption(user=password, owner=password, R=6),
        )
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
