from django.db import migrations

REFERENCES = [
    ("cbi_instructions", "تعليمات البنك المركزي العراقي", "Central Bank of Iraq instructions"),
    ("cbi_payment_regulations", "CBI Payment Regulations", "CBI Payment Regulations"),
    ("iso_27001", "ISO 27001", "ISO 27001"),
    ("iia_standards", "معايير IIA", "IIA Standards"),
    ("law_39_2015", "قانون رقم 39 لسنة 2015", "Law No. 39 of 2015"),
    ("not_specified", "غير وارد", "Not specified"),
    ("pci_dss_cpp", "PCI-DSS وPCI-CPP", "PCI-DSS and PCI-CPP"),
]


def seed_mandatory_references(apps, schema_editor):
    MandatoryReference = apps.get_model("planning", "MandatoryReference")
    for code, name_ar, name_en in REFERENCES:
        MandatoryReference.objects.get_or_create(
            code=code,
            defaults={"name_ar": name_ar, "name_en": name_en},
        )


def remove_mandatory_references(apps, schema_editor):
    MandatoryReference = apps.get_model("planning", "MandatoryReference")
    MandatoryReference.objects.filter(code__in=[item[0] for item in REFERENCES]).delete()


class Migration(migrations.Migration):
    dependencies = [
        ("planning", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(seed_mandatory_references, remove_mandatory_references),
    ]
