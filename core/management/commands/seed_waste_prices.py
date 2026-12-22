from django.core.management.base import BaseCommand
from core.models import WastePricing


WASTE_PRICES = [
    {"waste_type": "Rice straw",         "price": 400},
    {"waste_type": "Rice husk",          "price": 400},
    {"waste_type": "Wheat straw",        "price": 400},
    {"waste_type": "Sugarcane bagasse",  "price": 250},
    {"waste_type": "Sugarcane leaves",   "price": 250},
    {"waste_type": "Cotton stalks",      "price": 350},
    {"waste_type": "Soybean stalks",     "price": 350},
    {"waste_type": "Corn cobs",          "price": 550},
    {"waste_type": "Corn stalks",        "price": 250},
    {"waste_type": "Groundnut shells",   "price": 550},
    {"waste_type": "Coconut husk",       "price": 650},
    {"waste_type": "Coconut shells",     "price": 1400},
    {"waste_type": "Mustard stalks",     "price": 350},
    {"waste_type": "Banana stems",       "price": 250},
    {"waste_type": "Pulse crop stalks",  "price": 350},
]


class Command(BaseCommand):
    help = "Seed WastePricing table with approximate agricultural waste prices per quintal (INR)"

    def handle(self, *args, **options):
        created = 0
        updated = 0

        for entry in WASTE_PRICES:
            obj, is_new = WastePricing.objects.update_or_create(
                waste_type=entry["waste_type"],
                defaults={"price": entry["price"]},
            )
            if is_new:
                created += 1
            else:
                updated += 1

        self.stdout.write(
            self.style.SUCCESS(
                f"Done -- {created} record(s) created, {updated} record(s) updated."
            )
        )
