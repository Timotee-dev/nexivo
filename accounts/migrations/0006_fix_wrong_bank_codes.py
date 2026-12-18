"""
The bank picker used codes Paystack doesn't accept for two banks
(Moniepoint MFB was 526, which is Parallex Bank; Kuda was 090270). Hosts who
picked them never got a Paystack subaccount. Point their saved code at the
right one so a subaccount retry succeeds.
"""
from django.db import migrations

FIXES = [("526", "Moniepoint", "50515"), ("090270", "Kuda", "50211")]


def forwards(apps, schema_editor):
    HostProfile = apps.get_model("accounts", "HostProfile")
    for wrong, name_part, right in FIXES:
        HostProfile.objects.filter(bank_code=wrong, bank_name__icontains=name_part).update(bank_code=right)


class Migration(migrations.Migration):
    dependencies = [("accounts", "0005_alter_auditlog_action")]
    operations = [migrations.RunPython(forwards, migrations.RunPython.noop)]
