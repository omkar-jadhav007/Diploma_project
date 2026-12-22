from django.db import models


class Farmer(models.Model):
    CONTRACT_CHOICES = [('Pending', 'Pending'), ('Accepted', 'Accepted')]

    name = models.CharField(max_length=100)
    email = models.EmailField(max_length=150, unique=True)
    phone = models.CharField(max_length=20, default='')
    address = models.TextField(null=True, blank=True)
    land_size = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True)
    crop_type = models.CharField(max_length=100, null=True, blank=True)
    password = models.CharField(max_length=255)
    points = models.IntegerField(default=0)
    profile_image = models.FileField(upload_to='profiles/', null=True, blank=True)
    contract_status = models.CharField(max_length=10, choices=CONTRACT_CHOICES, default='Pending')
    contract_date = models.DateField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'farmers'

    def __str__(self):
        return self.name


class Company(models.Model):
    company_name = models.CharField(max_length=150)
    email = models.EmailField(max_length=150, unique=True)
    phone = models.CharField(max_length=20, default='')
    address = models.TextField(null=True, blank=True)
    password = models.CharField(max_length=255)
    points = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'companies'
        verbose_name_plural = 'companies'

    def __str__(self):
        return self.company_name


class Admin(models.Model):
    username = models.CharField(max_length=100, unique=True)
    email = models.EmailField(max_length=150, unique=True)
    password = models.CharField(max_length=255)
    face_descriptor = models.TextField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'admin'

    def __str__(self):
        return self.username


class CompanyFertilizer(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='fertilizers')
    name = models.CharField(max_length=255)
    description = models.TextField(blank=True, default='')
    price = models.DecimalField(max_digits=10, decimal_places=2)
    points_price = models.IntegerField(default=0)
    package_weight = models.CharField(max_length=50, blank=True, default='25 kg')
    image = models.FileField(upload_to='fertilizers/', null=True, blank=True)
    quantity = models.IntegerField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'company_fertilizers'

    @property
    def effective_points_price(self):
        if self.points_price and self.points_price > 0:
            return self.points_price
        return int(self.price * 10) if self.price else 100


class FertilizerRequest(models.Model):
    STATUS = [('Pending', 'Pending'), ('Approved', 'Approved'), ('Rejected', 'Rejected')]

    farmer = models.ForeignKey(Farmer, on_delete=models.CASCADE, related_name='fertilizer_requests')
    crop_type = models.CharField(max_length=100)
    quantity = models.IntegerField()
    harvest_date = models.DateField()
    status = models.CharField(max_length=10, choices=STATUS, default='Pending')
    request_date = models.DateTimeField(auto_now_add=True)
    company_fertilizer = models.ForeignKey(CompanyFertilizer, on_delete=models.SET_NULL,
                                           null=True, blank=True)

    class Meta:
        db_table = 'fertilizer_requests'


class FarmWaste(models.Model):
    STATUS = [('Pending', 'Pending'), ('Approved', 'Approved'),
              ('Rejected', 'Rejected'), ('Sold', 'Sold')]

    farmer = models.ForeignKey(Farmer, on_delete=models.CASCADE, related_name='wastes')
    waste_type = models.CharField(max_length=100)
    quantity = models.IntegerField()
    price = models.DecimalField(max_digits=10, decimal_places=2)
    description = models.TextField(blank=True, default='')
    image = models.FileField(upload_to='uploads/', null=True, blank=True)
    status = models.CharField(max_length=10, choices=STATUS, default='Pending')
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'farm_waste'


class WastePurchase(models.Model):
    STATUS = [('Pending', 'Pending'), ('Completed', 'Completed')]

    waste = models.ForeignKey(FarmWaste, on_delete=models.CASCADE, related_name='purchases')
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='purchases')
    quantity = models.IntegerField()
    total_cost = models.DecimalField(max_digits=12, decimal_places=2)
    points_awarded = models.IntegerField(default=0)
    status = models.CharField(max_length=10, choices=STATUS, default='Pending')
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'waste_purchases'


class FertilizerOrder(models.Model):
    STATUS = [('Completed', 'Completed'), ('Delivered', 'Delivered'), ('Cancelled', 'Cancelled')]

    farmer = models.ForeignKey(Farmer, on_delete=models.CASCADE, related_name='fertilizer_orders')
    fertilizer = models.ForeignKey(CompanyFertilizer, on_delete=models.CASCADE, related_name='orders')
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='fertilizer_orders')
    quantity = models.IntegerField(default=1)
    points_spent = models.IntegerField(default=0)
    status = models.CharField(max_length=20, choices=STATUS, default='Completed')
    delivery_address = models.TextField(blank=True, default='')
    notes = models.TextField(blank=True, default='')
    date = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'fertilizer_orders'

    def __str__(self):
        return f"{self.farmer.name} - {self.fertilizer.name} ({self.quantity} pkgs)"


class CompanyPayoutRequest(models.Model):
    STATUS = [('Pending', 'Pending'), ('Approved', 'Approved'), ('Rejected', 'Rejected')]

    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name='payout_requests')
    points = models.IntegerField()
    amount = models.DecimalField(max_digits=12, decimal_places=2)  # In ₹
    payment_method = models.CharField(max_length=50, default='Bank Transfer')
    account_details = models.TextField()
    status = models.CharField(max_length=20, choices=STATUS, default='Pending')
    admin_notes = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)
    processed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        db_table = 'company_payout_requests'

    def __str__(self):
        return f"Payout #{self.id} - {self.company.company_name} (₹{self.amount})"


class WastePricing(models.Model):
    UNIT_CHOICES = [
        ('kg', 'Per Kg'),
        ('quintal', 'Per Quintal'),
    ]

    waste_type = models.CharField(max_length=100, unique=True)
    price = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    unit = models.CharField(max_length=10, choices=UNIT_CHOICES, default='kg')

    class Meta:
        db_table = 'waste_pricing'

    def get_unit_display_short(self):
        return '/kg' if self.unit == 'kg' else '/quintal'


class FarmerReview(models.Model):
    farmer = models.ForeignKey(Farmer, on_delete=models.CASCADE, null=True, related_name='reviews')
    rating = models.IntegerField(null=True)
    review_text = models.TextField(blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'farmer_reviews'


class Supplier(models.Model):
    """Transport supplier that farmers / companies can hire."""
    STATUS = [('Available', 'Available'), ('Unavailable', 'Unavailable')]

    name = models.CharField(max_length=100)
    email = models.EmailField(max_length=150, unique=True)
    supplier_id = models.CharField(max_length=50, unique=True)  # ID number
    password = models.CharField(max_length=255)
    phone = models.CharField(max_length=20)
    vehicle_type = models.CharField(max_length=100)
    vehicle_number = models.CharField(max_length=30, blank=True, default='')
    vehicle_capacity = models.IntegerField()  # kg
    location = models.CharField(max_length=200)
    licence_number = models.CharField(max_length=50)
    licence_image = models.FileField(upload_to='licences/', null=True, blank=True)
    price_per_km = models.DecimalField(max_digits=10, decimal_places=2)
    status = models.CharField(max_length=12, choices=STATUS, default='Available')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'suppliers'

    def __str__(self):
        return self.name


class HireRequest(models.Model):
    """A farmer/company asking a supplier to transport waste (acts as the supplier's notification)."""
    STATUS = [('Pending', 'Pending'), ('Accepted', 'Accepted'),
              ('Declined', 'Declined'), ('Completed', 'Completed')]

    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name='hire_requests')
    farmer = models.ForeignKey(Farmer, on_delete=models.CASCADE, null=True, blank=True,
                               related_name='hire_requests')
    company = models.ForeignKey(Company, on_delete=models.CASCADE, null=True, blank=True,
                                related_name='hire_requests')
    waste = models.ForeignKey(FarmWaste, on_delete=models.SET_NULL, null=True, blank=True,
                              related_name='hire_requests')
    purchase = models.ForeignKey(WastePurchase, on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name='hire_requests')
    pickup_address = models.TextField()
    drop_address = models.TextField(blank=True, default='')
    notes = models.TextField(blank=True, default='')
    status = models.CharField(max_length=10, choices=STATUS, default='Pending')
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        db_table = 'hire_requests'

    # ---- helpers used by templates ----
    @property
    def requester_role(self):
        return 'Farmer' if self.farmer_id else 'Company'

    @property
    def requester_name(self):
        return self.farmer.name if self.farmer_id else self.company.company_name

    @property
    def requester_phone(self):
        return self.farmer.phone if self.farmer_id else self.company.phone

    @property
    def requester_email(self):
        return self.farmer.email if self.farmer_id else self.company.email

    @property
    def quantity(self):
        if self.purchase_id:
            return self.purchase.quantity
        return self.waste.quantity if self.waste_id else None
