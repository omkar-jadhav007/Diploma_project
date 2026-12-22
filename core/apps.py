from django.apps import AppConfig
from django.db.models.signals import post_migrate


def seed_defaults(sender, **kwargs):
    """After `migrate`: create the default admin and waste prices if missing."""
    from django.contrib.auth.hashers import make_password
    from .models import Admin, WastePricing

    if not Admin.objects.exists():
        Admin.objects.create(username='admin', email='admin@agrocycle.com',
                             password=make_password('admin123'))
    for waste_type, price in [('Organic', 5.00), ('Plastic', 2.00),
                              ('Metal', 15.00), ('Crop Residue', 3.50)]:
        WastePricing.objects.get_or_create(waste_type=waste_type, defaults={'price': price})


class CoreConfig(AppConfig):
    name = 'core'

    def ready(self):
        post_migrate.connect(seed_defaults, sender=self)
