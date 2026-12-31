from decimal import Decimal
from django.contrib.auth.models import User
from django.core.exceptions import ValidationError
from django.db import models
from django.db.models import Q


# UserProfile to extend User with student_id
class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE)
    student_id = models.CharField(max_length=20, unique=True, null=True, blank=True)
    phone_number = models.CharField(max_length=15, blank=True, null=True)
    department = models.CharField(max_length=50, choices=[
        ('computer_science', 'Computer Science'),
        ('engineering', 'Engineering'),
        ('arts', 'Arts & Design'),
        ('business', 'Business'),
        ('science', 'Science'),
        ('medicine', 'Medicine'),
        ('law', 'Law'),
        ('education', 'Education'),
        ('other', 'Other')
    ], default='other', blank=True)
    year_of_study = models.CharField(max_length=20, choices=[
        ('1', '1st Year'),
        ('2', '2nd Year'),
        ('3', '3rd Year'),
        ('4', '4th Year'),
        ('5', '5th Year'),
        ('graduate', 'Graduate'),
        ('phd', 'PhD')
    ], default='1', blank=True)
    college_email = models.EmailField(blank=True, null=True)
    is_college_verified = models.BooleanField(default=False)
    has_completed_onboarding = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True, null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    def __str__(self):
        return f"{self.user.username} ({self.student_id})"


# Item model for listings
class Item(models.Model):
    CATEGORY_CHOICES = [
        ('textbook', 'Textbook'),
        ('equipment', 'Lab Equipment'),
        ('decor', 'Room Decor'),
        ('appliance', 'Mini-Fridge/Appliance'),
        ('other', 'Other'),
    ]
    CONDITION_CHOICES = [
        ('new', 'New'),
        ('like_new', 'Like New'),
        ('good', 'Good'),
        ('fair', 'Fair'),
    ]
    name = models.CharField(max_length=100)
    description = models.TextField()
    category = models.CharField(max_length=20, choices=CATEGORY_CHOICES)
    condition = models.CharField(max_length=20, choices=CONDITION_CHOICES, null=True, blank=True)
    price = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    stock_quantity = models.PositiveIntegerField(default=1)
    desired_swap_item = models.CharField(max_length=100, null=True, blank=True)
    image1 = models.ImageField(upload_to='item_images/', null=True, blank=True)
    image2 = models.ImageField(upload_to='item_images/', null=True, blank=True)
    seller = models.ForeignKey(User, on_delete=models.CASCADE)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True, null=True, blank=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(price__isnull=True) | Q(price__gte=Decimal('0.00')),
                name='item_price_non_negative',
            ),
        ]

    def clean(self):
        if self.price is not None and self.price < Decimal('0.00'):
            raise ValidationError({'price': 'Price cannot be negative.'})

    @property
    def is_available_for_purchase(self):
        return (
            self.is_active
            and self.stock_quantity > 0
            and self.price is not None
            and self.price > Decimal('0.00')
        )

    def __str__(self):
        return self.name


# Message model for internal messaging
class Message(models.Model):
    sender = models.ForeignKey(User, related_name='sent_messages', on_delete=models.CASCADE)
    receiver = models.ForeignKey(User, related_name='received_messages', on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    content = models.TextField()
    timestamp = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"From {self.sender.username} to {self.receiver.username} about {self.item.name}"


# Cart model for shopping cart functionality
class Cart(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return f"Cart for {self.user.username}"

    def get_total_price(self):
        total = Decimal('0.00')
        for item in self.cartitem_set.select_related('item').all():
            total += item.get_total_price()
        return total.quantize(Decimal('0.01'))

    def get_total_items(self):
        return sum(item.quantity for item in self.cartitem_set.all())


# CartItem model for individual items in cart
class CartItem(models.Model):
    cart = models.ForeignKey(Cart, on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    quantity = models.PositiveIntegerField(default=1)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['cart', 'item'], name='unique_cart_item'),
            models.CheckConstraint(condition=Q(quantity__gte=1), name='cartitem_qty_positive'),
        ]

    def __str__(self):
        return f"{self.quantity}x {self.item.name} in {self.cart.user.username}'s cart"

    def get_total_price(self):
        if self.item.price is None:
            return Decimal('0.00')
        return (self.item.price * Decimal(self.quantity)).quantize(Decimal('0.01'))


# Order model for completed purchases
class Order(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('confirmed', 'Confirmed'),
        ('shipped', 'Shipped'),
        ('delivered', 'Delivered'),
        ('cancelled', 'Cancelled'),
    ]

    PAYMENT_STATUS_CHOICES = [
        ('unpaid', 'Unpaid'),
        ('cod_pending', 'Cash on Delivery (Pay on Pickup)'),
        ('paid', 'Paid Online'),
        ('failed', 'Payment Failed'),
        ('refunded', 'Refunded'),
    ]

    ALLOWED_STATUS_TRANSITIONS = {
        'pending': {'confirmed', 'cancelled'},
        'confirmed': {'shipped', 'cancelled'},
        'shipped': {'delivered'},
        'delivered': set(),
        'cancelled': set(),
    }

    buyer = models.ForeignKey(User, on_delete=models.CASCADE)
    seller = models.ForeignKey(User, related_name='sold_orders', on_delete=models.CASCADE)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    payment_status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default='unpaid')
    total_amount = models.DecimalField(max_digits=10, decimal_places=2)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    shipping_address = models.TextField(blank=True, null=True)
    phone_number = models.CharField(max_length=20, blank=True, default='')
    payment_method = models.CharField(max_length=50, blank=True, null=True)
    idempotency_key = models.CharField(max_length=100, blank=True, null=True, db_index=True)
    stock_restored = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(total_amount__gte=Decimal('0.00')),
                name='order_total_non_negative',
            ),
            models.UniqueConstraint(
                fields=['buyer', 'idempotency_key'],
                condition=Q(idempotency_key__isnull=False),
                name='unique_buyer_order_idempotency_key',
            ),
        ]

    def can_transition_to(self, new_status):
        return new_status in self.ALLOWED_STATUS_TRANSITIONS.get(self.status, set())

    def __str__(self):
        return f"Order {self.id} by {self.buyer.username}"


# OrderItem model for individual items in orders
class OrderItem(models.Model):
    order = models.ForeignKey(Order, on_delete=models.CASCADE)
    item = models.ForeignKey(Item, on_delete=models.CASCADE)
    quantity = models.PositiveIntegerField(default=1)
    price_at_time = models.DecimalField(max_digits=8, decimal_places=2)

    class Meta:
        constraints = [
            models.CheckConstraint(condition=Q(quantity__gte=1), name='orderitem_qty_positive'),
            models.CheckConstraint(
                condition=Q(price_at_time__gte=Decimal('0.00')),
                name='orderitem_price_non_negative',
            ),
        ]

    def __str__(self):
        return f"{self.quantity}x {self.item.name} in Order {self.order.id}"

    def get_total_price(self):
        return (self.price_at_time * Decimal(self.quantity)).quantize(Decimal('0.01'))


# Payment model for Stripe / Razorpay / COD tracking
class Payment(models.Model):
    PAYMENT_STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('processing', 'Processing'),
        ('completed', 'Completed'),
        ('failed', 'Failed'),
        ('refunded', 'Refunded'),
    ]

    PAYMENT_METHOD_CHOICES = [
        ('stripe', 'Stripe'),
        ('razorpay', 'Razorpay'),
        ('cod', 'Cash on Delivery'),
    ]

    order = models.ForeignKey(Order, on_delete=models.CASCADE, related_name='payments')
    amount = models.DecimalField(max_digits=10, decimal_places=2)
    currency = models.CharField(max_length=3, default='INR')
    status = models.CharField(max_length=20, choices=PAYMENT_STATUS_CHOICES, default='pending')
    payment_method = models.CharField(max_length=20, choices=PAYMENT_METHOD_CHOICES, default='cod')
    provider_order_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    provider_payment_id = models.CharField(max_length=255, blank=True, null=True, db_index=True)
    stripe_payment_intent_id = models.CharField(max_length=255, blank=True, null=True)
    stripe_charge_id = models.CharField(max_length=255, blank=True, null=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=Q(amount__gte=Decimal('0.00')),
                name='payment_amount_non_negative',
            ),
            models.UniqueConstraint(
                fields=['stripe_payment_intent_id'],
                condition=Q(stripe_payment_intent_id__isnull=False),
                name='unique_stripe_payment_intent_id',
            ),
            models.UniqueConstraint(
                fields=['provider_payment_id'],
                condition=Q(provider_payment_id__isnull=False),
                name='unique_provider_payment_id',
            ),
        ]

    def __str__(self):
        return f"Payment {self.id} - Order {self.order.id} - {self.payment_method} - {self.status}"

    def get_amount_display(self):
        return f"{self.currency} {self.amount}"


class WebhookEvent(models.Model):
    """Stores processed webhook event IDs to guarantee replay/duplicate safety."""
    provider = models.CharField(max_length=30)
    event_id = models.CharField(max_length=255)
    event_type = models.CharField(max_length=100)
    processed_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['provider', 'event_id'],
                name='unique_webhook_provider_event_id',
            ),
        ]
        ordering = ['-processed_at']

    def __str__(self):
        return f"{self.provider}:{self.event_id} ({self.event_type})"


class Notification(models.Model):
    NOTIFICATION_TYPES = [
        ('item_added', 'Item Added'),
        ('item_sold', 'Item Sold'),
        ('item_purchased', 'Item Purchased'),
        ('review_received', 'Review Received'),
        ('message_received', 'Message Received'),
        ('order_status', 'Order Status Update'),
    ]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifications')
    notification_type = models.CharField(max_length=20, choices=NOTIFICATION_TYPES)
    title = models.CharField(max_length=255)
    message = models.TextField()
    related_item = models.ForeignKey(Item, on_delete=models.CASCADE, null=True, blank=True)
    related_order = models.ForeignKey(Order, on_delete=models.CASCADE, null=True, blank=True)
    is_read = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} - {self.title}"


class Review(models.Model):
    RATING_CHOICES = [
        (1, '1 - Poor'),
        (2, '2 - Fair'),
        (3, '3 - Good'),
        (4, '4 - Very Good'),
        (5, '5 - Excellent'),
    ]

    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='reviews')
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reviews')
    rating = models.IntegerField(choices=RATING_CHOICES)
    title = models.CharField(max_length=255)
    comment = models.TextField()
    is_verified_purchase = models.BooleanField(default=False)
    helpful_votes = models.IntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        unique_together = ['item', 'user']
        ordering = ['-created_at']
        constraints = [
            models.CheckConstraint(
                condition=Q(rating__gte=1) & Q(rating__lte=5),
                name='review_rating_1_to_5',
            ),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.item.name} - {self.rating} stars"

    def get_star_display(self):
        return '★' * self.rating + '☆' * (5 - self.rating)


class ChatMessage(models.Model):
    MESSAGE_TYPES = [
        ('user', 'User Message'),
        ('bot', 'Bot Response'),
    ]

    session_id = models.CharField(max_length=100)
    message_type = models.CharField(max_length=10, choices=MESSAGE_TYPES)
    content = models.TextField()
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['timestamp']

    def __str__(self):
        return f"{self.session_id} - {self.message_type} - {self.timestamp}"


# Swap/Barter System
class SwapProposal(models.Model):
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('accepted', 'Accepted'),
        ('rejected', 'Rejected'),
        ('cancelled', 'Cancelled'),
    ]

    proposer = models.ForeignKey(User, related_name='swap_proposals_sent', on_delete=models.CASCADE)
    receiver = models.ForeignKey(User, related_name='swap_proposals_received', on_delete=models.CASCADE)
    offered_item = models.ForeignKey(Item, related_name='offered_in_swaps', on_delete=models.CASCADE)
    requested_item = models.ForeignKey(Item, related_name='requested_in_swaps', on_delete=models.CASCADE)
    message = models.TextField(max_length=300, blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Swap: {self.offered_item.name} for {self.requested_item.name}"


# Watchlist & Price Alerts
class Watchlist(models.Model):
    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name='watchlist')
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='watchers')
    price_threshold = models.DecimalField(max_digits=8, decimal_places=2, null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ['user', 'item']
        ordering = ['-created_at']

    def __str__(self):
        return f"{self.user.username} watching {self.item.name}"


# Item Reporting System
class Report(models.Model):
    REASON_CHOICES = [
        ('spam', 'Spam or misleading'),
        ('fake', 'Fake or counterfeit item'),
        ('prohibited', 'Prohibited item'),
        ('other', 'Other'),
    ]
    STATUS_CHOICES = [
        ('pending', 'Pending'),
        ('reviewed', 'Reviewed'),
        ('resolved', 'Resolved'),
        ('dismissed', 'Dismissed'),
    ]

    reporter = models.ForeignKey(User, on_delete=models.CASCADE, related_name='reports_made')
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='reports')
    reason = models.CharField(max_length=20, choices=REASON_CHOICES)
    description = models.TextField(blank=True)
    status = models.CharField(max_length=20, choices=STATUS_CHOICES, default='pending')
    created_at = models.DateTimeField(auto_now_add=True)
    reviewed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        return f"Report by {self.reporter.username} on {self.item.name}"


# College Email Verification
class CollegeDomain(models.Model):
    college_name = models.CharField(max_length=200)
    domain = models.CharField(max_length=100, unique=True)
    city = models.CharField(max_length=100)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.college_name} ({self.domain})"


# Item View Tracking for Analytics
class ItemView(models.Model):
    item = models.ForeignKey(Item, on_delete=models.CASCADE, related_name='views')
    viewer_ip = models.GenericIPAddressField()
    session_id = models.CharField(max_length=100, null=True, blank=True)
    timestamp = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-timestamp']

    def __str__(self):
        return f"View on {self.item.name} at {self.timestamp}"


# Campus Meetup Points
class MeetupPoint(models.Model):
    name = models.CharField(max_length=100)
    description = models.TextField(blank=True)
    latitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    longitude = models.DecimalField(max_digits=9, decimal_places=6, null=True, blank=True)
    college = models.CharField(max_length=200, blank=True)
    is_active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return self.name
