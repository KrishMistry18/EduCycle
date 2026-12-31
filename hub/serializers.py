from decimal import Decimal
from django.contrib.auth.models import User
from django.db.models import Avg
from rest_framework import serializers
from .models import (
    CollegeDomain,
    Cart,
    CartItem,
    Item,
    MeetupPoint,
    Message,
    Notification,
    Order,
    OrderItem,
    Report,
    Review,
    SwapProposal,
    Watchlist,
)
from .validators import validate_uploaded_image


class UserPublicSerializer(serializers.ModelSerializer):
    """Safe public user representation (omits email and private fields)."""
    is_college_verified = serializers.SerializerMethodField()
    avg_rating = serializers.SerializerMethodField()
    review_count = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'first_name', 'last_name',
            'is_college_verified', 'avg_rating', 'review_count',
        ]
        read_only_fields = fields

    def get_is_college_verified(self, obj):
        try:
            return obj.userprofile.is_college_verified
        except Exception:
            return False

    def get_avg_rating(self, obj):
        result = Review.objects.filter(item__seller=obj).aggregate(avg=Avg('rating'))
        avg = result.get('avg')
        return round(avg, 1) if avg is not None else None

    def get_review_count(self, obj):
        return Review.objects.filter(item__seller=obj).count()


class UserSerializer(UserPublicSerializer):
    """Private serializer returned only to the authenticated owner or staff."""
    class Meta(UserPublicSerializer.Meta):
        fields = UserPublicSerializer.Meta.fields + ['email', 'date_joined']
        read_only_fields = ['id', 'date_joined', 'is_college_verified', 'avg_rating', 'review_count']


class ItemSerializer(serializers.ModelSerializer):
    seller = UserPublicSerializer(read_only=True)
    category_display = serializers.CharField(source='get_category_display', read_only=True)
    condition_display = serializers.CharField(source='get_condition_display', read_only=True)
    image_url = serializers.SerializerMethodField()
    image2_url = serializers.SerializerMethodField()
    view_count = serializers.SerializerMethodField()
    is_available_for_purchase = serializers.BooleanField(read_only=True)

    class Meta:
        model = Item
        fields = [
            'id', 'name', 'description', 'category', 'category_display',
            'condition', 'condition_display', 'price', 'stock_quantity',
            'is_available_for_purchase', 'desired_swap_item',
            'seller', 'is_active', 'created_at', 'updated_at',
            'image1', 'image_url', 'image2', 'image2_url', 'view_count',
        ]
        read_only_fields = ['id', 'seller', 'created_at', 'updated_at']

    def validate_price(self, value):
        if value is not None and value <= Decimal('0.00'):
            raise serializers.ValidationError('Price must be greater than zero (or null for swap only).')
        return value

    def validate_stock_quantity(self, value):
        if value is not None and value < 0:
            raise serializers.ValidationError('Stock quantity cannot be negative.')
        return value

    def validate_image1(self, value):
        return validate_uploaded_image(value)

    def validate_image2(self, value):
        return validate_uploaded_image(value)

    def get_image_url(self, obj):
        if obj.image1:
            request = self.context.get('request')
            return request.build_absolute_uri(obj.image1.url) if request else obj.image1.url
        return None

    def get_image2_url(self, obj):
        if obj.image2:
            request = self.context.get('request')
            return request.build_absolute_uri(obj.image2.url) if request else obj.image2.url
        return None

    def get_view_count(self, obj):
        return obj.views.count()


class ItemCreateSerializer(serializers.ModelSerializer):
    class Meta:
        model = Item
        fields = [
            'name', 'description', 'category', 'condition',
            'price', 'stock_quantity', 'desired_swap_item', 'image1', 'image2',
        ]

    def validate_price(self, value):
        if value is not None and value <= Decimal('0.00'):
            raise serializers.ValidationError('Price must be greater than zero (or null for swap only).')
        return value

    def validate_stock_quantity(self, value):
        if value is not None and value < 1:
            raise serializers.ValidationError('Initial stock quantity must be at least 1.')
        return value

    def validate_image1(self, value):
        return validate_uploaded_image(value)

    def validate_image2(self, value):
        return validate_uploaded_image(value)

    def create(self, validated_data):
        validated_data['seller'] = self.context['request'].user
        return super().create(validated_data)


class MessageSerializer(serializers.ModelSerializer):
    sender = UserPublicSerializer(read_only=True)
    receiver = UserPublicSerializer(read_only=True)
    item = ItemSerializer(read_only=True)
    item_id = serializers.PrimaryKeyRelatedField(
        queryset=Item.objects.filter(is_active=True), source='item', write_only=True
    )

    class Meta:
        model = Message
        fields = ['id', 'sender', 'receiver', 'item', 'item_id', 'content', 'timestamp']
        read_only_fields = ['id', 'sender', 'receiver', 'timestamp']

    def validate_content(self, value):
        cleaned = (value or '').strip()
        if not cleaned:
            raise serializers.ValidationError('Message content cannot be empty.')
        if len(cleaned) > 2000:
            raise serializers.ValidationError('Message cannot exceed 2000 characters.')
        return cleaned


class CartItemSerializer(serializers.ModelSerializer):
    item = ItemSerializer(read_only=True)
    total_price = serializers.SerializerMethodField()

    class Meta:
        model = CartItem
        fields = ['id', 'item', 'quantity', 'total_price', 'added_at']
        read_only_fields = ['id', 'item', 'added_at']

    def get_total_price(self, obj):
        return str(obj.get_total_price())


class CartSerializer(serializers.ModelSerializer):
    items = CartItemSerializer(source='cartitem_set', many=True, read_only=True)
    total_items = serializers.SerializerMethodField()
    total_amount = serializers.SerializerMethodField()
    total_price = serializers.SerializerMethodField()

    class Meta:
        model = Cart
        fields = ['id', 'user', 'items', 'total_items', 'total_amount', 'total_price', 'created_at']
        read_only_fields = fields

    def get_total_items(self, obj):
        return obj.get_total_items()

    def get_total_amount(self, obj):
        return str(obj.get_total_price())

    def get_total_price(self, obj):
        return str(obj.get_total_price())


class OrderItemSerializer(serializers.ModelSerializer):
    item = ItemSerializer(read_only=True)
    line_total = serializers.SerializerMethodField()

    class Meta:
        model = OrderItem
        fields = ['id', 'item', 'quantity', 'price_at_time', 'line_total']
        read_only_fields = fields

    def get_line_total(self, obj):
        return str(obj.get_total_price())


class OrderSerializer(serializers.ModelSerializer):
    items = OrderItemSerializer(source='orderitem_set', many=True, read_only=True)
    buyer = UserPublicSerializer(read_only=True)
    seller = UserPublicSerializer(read_only=True)

    class Meta:
        model = Order
        fields = [
            'id', 'buyer', 'seller', 'items', 'total_amount',
            'status', 'payment_status', 'shipping_address', 'phone_number',
            'payment_method', 'stock_restored', 'created_at', 'updated_at',
        ]
        read_only_fields = fields


class SearchSerializer(serializers.Serializer):
    query = serializers.CharField(max_length=200, required=False, allow_blank=True)
    category = serializers.CharField(max_length=50, required=False, allow_blank=True)
    min_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, min_value=Decimal('0.00')
    )
    max_price = serializers.DecimalField(
        max_digits=10, decimal_places=2, required=False, min_value=Decimal('0.00')
    )
    sort_by = serializers.ChoiceField(
        choices=['name', 'price', 'created_at', '-name', '-price', '-created_at'],
        required=False,
    )


class UserProfileSerializer(serializers.ModelSerializer):
    items_count = serializers.SerializerMethodField()
    messages_count = serializers.SerializerMethodField()
    is_college_verified = serializers.SerializerMethodField()
    has_completed_onboarding = serializers.SerializerMethodField()

    class Meta:
        model = User
        fields = [
            'id', 'username', 'email', 'first_name', 'last_name',
            'date_joined', 'items_count', 'messages_count',
            'is_college_verified', 'has_completed_onboarding',
        ]
        read_only_fields = ['id', 'username', 'date_joined', 'is_college_verified', 'has_completed_onboarding']

    def get_items_count(self, obj):
        return obj.item_set.filter(is_active=True).count()

    def get_messages_count(self, obj):
        return obj.received_messages.count()

    def get_is_college_verified(self, obj):
        try:
            return obj.userprofile.is_college_verified
        except Exception:
            return False

    def get_has_completed_onboarding(self, obj):
        try:
            return obj.userprofile.has_completed_onboarding
        except Exception:
            return False


class SwapProposalSerializer(serializers.ModelSerializer):
    proposer = UserPublicSerializer(read_only=True)
    receiver = UserPublicSerializer(read_only=True)
    offered_item = ItemSerializer(read_only=True)
    requested_item = ItemSerializer(read_only=True)
    offered_item_id = serializers.PrimaryKeyRelatedField(
        queryset=Item.objects.filter(is_active=True), source='offered_item', write_only=True
    )
    requested_item_id = serializers.PrimaryKeyRelatedField(
        queryset=Item.objects.filter(is_active=True), source='requested_item', write_only=True
    )

    class Meta:
        model = SwapProposal
        fields = [
            'id', 'proposer', 'receiver', 'offered_item', 'requested_item',
            'offered_item_id', 'requested_item_id', 'message', 'status',
            'created_at', 'updated_at',
        ]
        read_only_fields = ['id', 'proposer', 'receiver', 'status', 'created_at', 'updated_at']


class WatchlistSerializer(serializers.ModelSerializer):
    item = ItemSerializer(read_only=True)
    item_id = serializers.PrimaryKeyRelatedField(
        queryset=Item.objects.filter(is_active=True), source='item', write_only=True
    )

    class Meta:
        model = Watchlist
        fields = ['id', 'item', 'item_id', 'price_threshold', 'created_at']
        read_only_fields = ['id', 'created_at']

    def validate_price_threshold(self, value):
        if value is not None and value <= Decimal('0.00'):
            raise serializers.ValidationError('Price threshold must be positive.')
        return value


class ReportSerializer(serializers.ModelSerializer):
    class Meta:
        model = Report
        fields = ['id', 'item', 'reason', 'description', 'status', 'created_at']
        read_only_fields = ['id', 'status', 'created_at']

    def create(self, validated_data):
        validated_data['reporter'] = self.context['request'].user
        return super().create(validated_data)


class NotificationSerializer(serializers.ModelSerializer):
    related_item = ItemSerializer(read_only=True)

    class Meta:
        model = Notification
        fields = [
            'id', 'notification_type', 'title', 'message',
            'related_item', 'related_order', 'is_read', 'created_at',
        ]
        read_only_fields = fields


class ReviewSerializer(serializers.ModelSerializer):
    user = UserPublicSerializer(read_only=True)
    item = ItemSerializer(read_only=True)
    item_id = serializers.PrimaryKeyRelatedField(
        queryset=Item.objects.all(), source='item', write_only=True
    )

    class Meta:
        model = Review
        fields = [
            'id', 'item', 'item_id', 'user', 'rating', 'title', 'comment',
            'is_verified_purchase', 'helpful_votes', 'created_at',
        ]
        read_only_fields = ['id', 'user', 'is_verified_purchase', 'helpful_votes', 'created_at']

    def validate_rating(self, value):
        if value < 1 or value > 5:
            raise serializers.ValidationError('Rating must be between 1 and 5.')
        return value


class CollegeDomainSerializer(serializers.ModelSerializer):
    class Meta:
        model = CollegeDomain
        fields = ['id', 'college_name', 'domain', 'city']


class MeetupPointSerializer(serializers.ModelSerializer):
    class Meta:
        model = MeetupPoint
        fields = ['id', 'name', 'description', 'latitude', 'longitude', 'college']
