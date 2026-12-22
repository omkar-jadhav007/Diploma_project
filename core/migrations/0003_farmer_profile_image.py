from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [('core', '0002_supplier_hirerequest')]

    operations = [
        migrations.AddField(
            model_name='farmer',
            name='profile_image',
            field=models.FileField(blank=True, null=True, upload_to='profiles/'),
        ),
    ]
