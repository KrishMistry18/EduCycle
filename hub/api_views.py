import json
import logging
import os
from datetime import timedelta

from django.contrib.auth.models import User
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db.models import Q
from django.utils import timezone
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, mixins, status, viewsets
from rest_framework.decorators import action
from rest_framework.permissions import AllowAny, IsAuthenticated, IsAuthenticatedOrReadOnly
from rest_framework.response import Response
from rest_framework.throttling import ScopedRateThrottle
from rest_framework.views import APIView
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from .marketplace_service import (
    MarketplaceError,
    add_item_to_cart,
    cancel_order as service_cancel_order,
    cancel_swap as service_cancel_swap,
    checkout_cart,
    create_swap_proposal,
    has_verified_purchase,
    respond_to_swap,
    transition_order_status,
)
from .models import (
    Cart,
    Item,
    ItemView,
    MeetupPoint,
    Message,
    Notification,
    Order,
    Report,
    Review,
    SwapProposal,
    UserProfile,
    Watchlist,
)
from .permissions import (
    IsOrderParticipant,
    IsReviewOwnerOrReadOnly,
    IsSelfOrStaff,
    IsSellerOrReadOnly,
)
from .serializers import (
    CartItemSerializer,
    CartSerializer,
    ItemCreateSerializer,
    ItemSerializer,
    MeetupPointSerializer,
    MessageSerializer,
    NotificationSerializer,
    OrderSerializer,
    ReportSerializer,
    ReviewSerializer,
    SearchSerializer,
    SwapProposalSerializer,
    UserProfileSerializer,
    UserSerializer,
    WatchlistSerializer,
)

logger = logging.getLogger(__name__)


class ThrottledTokenObtainPairView(TokenObtainPairView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'


class ThrottledTokenRefreshView(TokenRefreshView):
    throttle_classes = [ScopedRateThrottle]
    throttle_scope = 'auth'


class ItemViewSet(viewsets.ModelViewSet):
    serializer_class = ItemSerializer
    permission_classes = [IsAuthenticatedOrReadOnly, IsSellerOrReadOnly]
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['category', 'seller', 'condition']
    search_fields = ['name', 'description', 'category']
    ordering_fields = ['name', 'price', 'created_at']
    ordering = ['-created_at']

    def get_queryset(self):
        return (
            Item.objects.filter(is_active=True)
            .select_related('seller', 'seller__userprofile')
            .prefetch_related('reviews', 'views')
            .order_by('-created_at')
        )

    def get_serializer_class(self):
        if self.action == 'create':
            return ItemCreateSerializer
        return ItemSerializer

    def perform_create(self, serializer):
        serializer.save(seller=self.request.user)

    @action(detail=False, methods=['get'])
    def search(self, request):
        serializer = SearchSerializer(data=request.query_params)
        if not serializer.is_valid():
            return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

        queryset = self.get_queryset()
        query = serializer.validated_data.get('query')
        if query:
            queryset = queryset.filter(
                Q(name__icontains=query)
                | Q(description__icontains=query)
                | Q(category__icontains=query)
            )
        category = serializer.validated_data.get('category')
        if category:
            queryset = queryset.filter(category=category)
        min_price = serializer.validated_data.get('min_price')
        max_price = serializer.validated_data.get('max_price')
        if min_price is not None:
            queryset = queryset.filter(price__gte=min_price)
        if max_price is not None:
            queryset = queryset.filter(price__lte=max_price)
        sort_by = serializer.validated_data.get('sort_by', '-created_at')
        queryset = queryset.order_by(sort_by)

        page = self.paginate_queryset(queryset)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        return Response(self.get_serializer(queryset, many=True).data)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated])
    def contact_seller(self, request, pk=None):
        item = self.get_object()
        if item.seller_id == request.user.id:
            return Response({'error': 'Cannot message yourself about your own listing.'}, status=status.HTTP_400_BAD_REQUEST)
        content = (request.data.get('content') or '').strip()
        if not content:
            return Response({'error': 'Message content is required.'}, status=status.HTTP_400_BAD_REQUEST)
        if len(content) > 2000:
            return Response({'error': 'Message cannot exceed 2000 characters.'}, status=status.HTTP_400_BAD_REQUEST)
        message = Message.objects.create(
            sender=request.user,
            receiver=item.seller,
            item=item,
            content=content,
        )
        return Response(MessageSerializer(message, context={'request': request}).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], permission_classes=[IsAuthenticated])
    def add_to_cart(self, request, pk=None):
        item = self.get_object()
        try:
            cart_item = add_item_to_cart(
                user=request.user,
                item_id=item.id,
                quantity=request.data.get('quantity', 1),
            )
        except MarketplaceError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(CartItemSerializer(cart_item, context={'request': request}).data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'])
    def track_view(self, request, pk=None):
        """Track item view for analytics (once per session)."""
        item = self.get_object()
        session_id = request.session.session_key or request.META.get('HTTP_X_SESSION_ID', '')[:100]
        viewer_ip = (request.META.get('REMOTE_ADDR') or '0.0.0.0')[:45]
        if session_id and not ItemView.objects.filter(item=item, session_id=session_id).exists():
            ItemView.objects.create(item=item, viewer_ip=viewer_ip, session_id=session_id)
        return Response({'status': 'ok'})


class MessageViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = MessageSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        return (
            Message.objects.filter(Q(sender=user) | Q(receiver=user))
            .select_related('sender', 'receiver', 'item')
            .order_by('-timestamp')
        )

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = serializer.validated_data['item']
        if item.seller_id == request.user.id:
            return Response(
                {'error': 'Cannot initiate a message to yourself on your own item.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        message = Message.objects.create(
            sender=request.user,
            receiver=item.seller,
            item=item,
            content=serializer.validated_data['content'],
        )
        return Response(
            MessageSerializer(message, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=['get'])
    def received(self, request):
        messages = Message.objects.filter(receiver=request.user).select_related('sender', 'receiver', 'item').order_by('-timestamp')
        page = self.paginate_queryset(messages)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        return Response(self.get_serializer(messages, many=True).data)

    @action(detail=False, methods=['get'])
    def sent(self, request):
        messages = Message.objects.filter(sender=request.user).select_related('sender', 'receiver', 'item').order_by('-timestamp')
        page = self.paginate_queryset(messages)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        return Response(self.get_serializer(messages, many=True).data)

    @action(detail=False, methods=['get'])
    def unread_notifications_count(self, request):
        count = Notification.objects.filter(user=request.user, is_read=False).count()
        return Response({'count': count})


class CartViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = CartSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Cart.objects.filter(user=self.request.user)

    @action(detail=False, methods=['get'])
    def my_cart(self, request):
        cart, _ = Cart.objects.get_or_create(user=request.user)
        return Response(self.get_serializer(cart).data)

    @action(detail=False, methods=['post'])
    def checkout(self, request):
        idempotency_key = (
            request.headers.get('Idempotency-Key')
            or request.data.get('idempotency_key')
        )
        try:
            orders, replayed = checkout_cart(
                buyer=request.user,
                shipping_address=request.data.get('shipping_address', ''),
                phone_number=request.data.get('phone_number', ''),
                payment_method=request.data.get('payment_method', 'pending'),
                idempotency_key=idempotency_key,
            )
        except MarketplaceError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        primary_order = orders[0]
        data = OrderSerializer(primary_order, context={'request': request}).data
        data['order_ids'] = [o.id for o in orders]
        data['replayed'] = replayed
        return Response(
            data,
            status=status.HTTP_200_OK if replayed else status.HTTP_201_CREATED,
        )


class OrderViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = OrderSerializer
    permission_classes = [IsAuthenticated, IsOrderParticipant]

    def get_queryset(self):
        user = self.request.user
        if self.action == 'list':
            qs = Order.objects.filter(buyer=user)
        else:
            qs = Order.objects.filter(Q(buyer=user) | Q(seller=user))
        return (
            qs.select_related('buyer', 'seller')
            .prefetch_related('orderitem_set__item__seller')
            .order_by('-created_at')
        )

    @action(detail=False, methods=['get'])
    def sold(self, request):
        orders = (
            Order.objects.filter(seller=request.user)
            .select_related('buyer', 'seller')
            .prefetch_related('orderitem_set__item')
            .order_by('-created_at')
        )
        page = self.paginate_queryset(orders)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        return Response(self.get_serializer(orders, many=True).data)

    @action(detail=True, methods=['post'])
    def cancel_order(self, request, pk=None):
        order = self.get_object()
        try:
            updated = service_cancel_order(order.id, request.user)
        except MarketplaceError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(self.get_serializer(updated).data)

    @action(detail=True, methods=['patch'])
    def update_status(self, request, pk=None):
        order = self.get_object()
        new_status = request.data.get('status', '')
        try:
            updated = transition_order_status(order.id, request.user, new_status)
        except MarketplaceError as exc:
            code = status.HTTP_403_FORBIDDEN if 'Only the seller' in str(exc) else status.HTTP_400_BAD_REQUEST
            return Response({'error': str(exc)}, status=code)
        return Response(self.get_serializer(updated).data)


class UserViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    mixins.UpdateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = UserSerializer
    permission_classes = [IsAuthenticated, IsSelfOrStaff]

    def get_queryset(self):
        if self.request.user.is_staff:
            return User.objects.all().order_by('id')
        return User.objects.filter(id=self.request.user.id)

    def get_permissions(self):
        if self.action == 'create':
            return [AllowAny()]
        return [IsAuthenticated(), IsSelfOrStaff()]

    def get_throttles(self):
        if self.action == 'create':
            self.throttle_scope = 'auth'
            return [ScopedRateThrottle()]
        return super().get_throttles()

    def create(self, request, *args, **kwargs):
        username = (request.data.get('username') or '').strip()
        email = (request.data.get('email') or '').strip().lower()
        password = request.data.get('password') or ''

        if not username or len(username) < 3:
            return Response({'username': ['Username must be at least 3 characters.']}, status=status.HTTP_400_BAD_REQUEST)
        if not email:
            return Response({'email': ['Email is required.']}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(username__iexact=username).exists():
            return Response({'username': ['This username is already taken.']}, status=status.HTTP_400_BAD_REQUEST)
        if User.objects.filter(email__iexact=email).exists():
            return Response({'email': ['This email address is already registered.']}, status=status.HTTP_400_BAD_REQUEST)

        try:
            validate_password(password)
        except DjangoValidationError as exc:
            return Response({'password': list(exc.messages)}, status=status.HTTP_400_BAD_REQUEST)

        user = User.objects.create_user(
            username=username,
            email=email,
            password=password,
            first_name=(request.data.get('first_name') or '').strip()[:30],
            last_name=(request.data.get('last_name') or '').strip()[:30],
        )
        UserProfile.objects.get_or_create(user=user)
        return Response(UserSerializer(user).data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'])
    def profile(self, request):
        return Response(UserProfileSerializer(request.user).data)

    @action(detail=False, methods=['put', 'patch'])
    def update_profile(self, request):
        serializer = UserProfileSerializer(request.user, data=request.data, partial=True)
        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)
        return Response(serializer.errors, status=status.HTTP_400_BAD_REQUEST)

    @action(detail=False, methods=['get'])
    def my_items(self, request):
        items = (
            Item.objects.filter(seller=request.user)
            .select_related('seller')
            .order_by('-created_at')
        )
        page = self.paginate_queryset(items)
        if page is not None:
            return self.get_paginated_response(ItemSerializer(page, many=True, context={'request': request}).data)
        return Response(ItemSerializer(items, many=True, context={'request': request}).data)

    @action(detail=False, methods=['post'])
    def complete_onboarding(self, request):
        profile, _ = UserProfile.objects.get_or_create(user=request.user)
        profile.has_completed_onboarding = True
        profile.save(update_fields=['has_completed_onboarding'])
        return Response({'status': 'ok'})


class SwapProposalViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = SwapProposalSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        user = self.request.user
        return (
            SwapProposal.objects.filter(Q(proposer=user) | Q(receiver=user))
            .select_related('proposer', 'receiver', 'offered_item', 'requested_item')
            .order_by('-created_at')
        )

    def create(self, request, *args, **kwargs):
        offered_item_id = request.data.get('offered_item_id')
        requested_item_id = request.data.get('requested_item_id')
        message = request.data.get('message', '')
        try:
            proposal = create_swap_proposal(
                proposer=request.user,
                offered_item_id=offered_item_id,
                requested_item_id=requested_item_id,
                message=message,
            )
        except MarketplaceError as exc:
            return Response({'error': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response(
            SwapProposalSerializer(proposal, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=['get'])
    def received(self, request):
        proposals = SwapProposal.objects.filter(receiver=request.user).order_by('-created_at')
        page = self.paginate_queryset(proposals)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        return Response(self.get_serializer(proposals, many=True).data)

    @action(detail=False, methods=['get'])
    def sent(self, request):
        proposals = SwapProposal.objects.filter(proposer=request.user).order_by('-created_at')
        page = self.paginate_queryset(proposals)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        return Response(self.get_serializer(proposals, many=True).data)

    @action(detail=True, methods=['patch'])
    def respond(self, request, pk=None):
        proposal = self.get_object()
        try:
            updated = respond_to_swap(proposal.id, request.user, request.data.get('status'))
        except MarketplaceError as exc:
            code = status.HTTP_403_FORBIDDEN if 'Only the receiving' in str(exc) else status.HTTP_400_BAD_REQUEST
            return Response({'error': str(exc)}, status=code)
        return Response(self.get_serializer(updated).data)

    @action(detail=True, methods=['patch'])
    def cancel(self, request, pk=None):
        proposal = self.get_object()
        try:
            updated = service_cancel_swap(proposal.id, request.user)
        except MarketplaceError as exc:
            code = status.HTTP_403_FORBIDDEN if 'Only the proposer' in str(exc) else status.HTTP_400_BAD_REQUEST
            return Response({'error': str(exc)}, status=code)
        return Response(self.get_serializer(updated).data)


class WatchlistViewSet(viewsets.ModelViewSet):
    serializer_class = WatchlistSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Watchlist.objects.filter(user=self.request.user).select_related('item__seller')

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = serializer.validated_data['item']
        entry, created = Watchlist.objects.get_or_create(
            user=request.user,
            item=item,
            defaults={'price_threshold': serializer.validated_data.get('price_threshold')},
        )
        return Response(
            WatchlistSerializer(entry, context={'request': request}).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )

    @action(detail=False, methods=['post'])
    def toggle(self, request):
        item_id = request.data.get('item_id')
        try:
            item = Item.objects.get(id=item_id, is_active=True)
        except (Item.DoesNotExist, ValueError, TypeError):
            return Response({'error': 'Item not found'}, status=status.HTTP_404_NOT_FOUND)
        existing = Watchlist.objects.filter(user=request.user, item=item).first()
        if existing:
            existing.delete()
            return Response({'status': 'removed', 'watchlisted': False})
        Watchlist.objects.create(user=request.user, item=item)
        return Response({'status': 'added', 'watchlisted': True})


class ReportViewSet(
    mixins.ListModelMixin,
    mixins.RetrieveModelMixin,
    mixins.CreateModelMixin,
    viewsets.GenericViewSet,
):
    serializer_class = ReportSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Report.objects.filter(reporter=self.request.user)


class NotificationViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = NotificationSerializer
    permission_classes = [IsAuthenticated]

    def get_queryset(self):
        return Notification.objects.filter(user=self.request.user).order_by('-created_at')

    @action(detail=True, methods=['patch'])
    def mark_read(self, request, pk=None):
        notification = self.get_object()
        notification.is_read = True
        notification.save(update_fields=['is_read'])
        return Response({'status': 'ok'})

    @action(detail=False, methods=['post'])
    def mark_all_read(self, request):
        Notification.objects.filter(user=request.user, is_read=False).update(is_read=True)
        return Response({'status': 'ok'})

    @action(detail=False, methods=['get'])
    def unread_count(self, request):
        count = Notification.objects.filter(user=request.user, is_read=False).count()
        return Response({'count': count})


class ReviewViewSet(viewsets.ModelViewSet):
    serializer_class = ReviewSerializer
    permission_classes = [IsAuthenticatedOrReadOnly, IsReviewOwnerOrReadOnly]

    def get_queryset(self):
        return Review.objects.select_related('user', 'item').order_by('-created_at')

    def create(self, request, *args, **kwargs):
        serializer = self.get_serializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        item = serializer.validated_data['item']
        if item.seller_id == request.user.id:
            return Response(
                {'error': 'You cannot review your own listing.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if not has_verified_purchase(request.user, item):
            return Response(
                {'error': 'Only buyers with a confirmed purchase can review this item.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        if Review.objects.filter(item=item, user=request.user).exists():
            return Response(
                {'error': 'You have already reviewed this item.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        review = Review.objects.create(
            item=item,
            user=request.user,
            rating=serializer.validated_data['rating'],
            title=serializer.validated_data['title'],
            comment=serializer.validated_data['comment'],
            is_verified_purchase=True,
        )
        return Response(
            ReviewSerializer(review, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )

    @action(detail=False, methods=['get'])
    def for_seller(self, request):
        seller_id = request.query_params.get('seller_id')
        if not seller_id:
            return Response({'error': 'seller_id required'}, status=status.HTTP_400_BAD_REQUEST)
        reviews = Review.objects.filter(item__seller_id=seller_id).select_related('user', 'item')
        page = self.paginate_queryset(reviews)
        if page is not None:
            return self.get_paginated_response(self.get_serializer(page, many=True).data)
        return Response(self.get_serializer(reviews, many=True).data)


class MeetupPointViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = MeetupPointSerializer
    permission_classes = [IsAuthenticatedOrReadOnly]
    queryset = MeetupPoint.objects.filter(is_active=True)


class SellerAnalyticsView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        user = request.user
        items = Item.objects.filter(seller=user)
        total_views = ItemView.objects.filter(item__seller=user).count()
        total_inquiries = Message.objects.filter(receiver=user).count()

        today = timezone.now().date()
        labels = []
        views_data = []
        for i in range(29, -1, -1):
            day = today - timedelta(days=i)
            labels.append(day.strftime('%b %d'))
            count = ItemView.objects.filter(item__seller=user, timestamp__date=day).count()
            views_data.append(count)

        listings = []
        for item in items:
            item_views = item.views.count()
            item_msgs = Message.objects.filter(item=item).count()
            days_listed = (timezone.now().date() - item.created_at.date()).days
            listings.append({
                'id': item.id,
                'name': item.name,
                'price': str(item.price) if item.price is not None else None,
                'stock_quantity': item.stock_quantity,
                'is_active': item.is_active,
                'views': item_views,
                'messages': item_msgs,
                'days_listed': days_listed,
                'image_url': request.build_absolute_uri(item.image1.url) if item.image1 else None,
            })

        top_item = max(listings, key=lambda x: x['views'], default=None) if listings else None

        return Response({
            'total_views': total_views,
            'total_inquiries': total_inquiries,
            'views_over_time': views_data,
            'views_labels': labels,
            'top_item': top_item,
            'listings': listings,
        })


class AIPriceSuggesterView(APIView):
    """Rule-based resale price estimator (uses OpenAI only if OPENAI_API_KEY is configured)."""
    permission_classes = [IsAuthenticated]

    def post(self, request):
        title = (request.data.get('title') or '').strip()[:120]
        category = (request.data.get('category') or 'other').strip()
        condition = (request.data.get('condition') or 'good').strip()

        openai_key = os.environ.get('OPENAI_API_KEY', '').strip()
        if openai_key:
            try:
                import openai
                client = openai.OpenAI(api_key=openai_key)
                prompt = (
                    f"Suggest a fair resale price in INR for a used campus item: {title}, "
                    f"Category: {category}, Condition: {condition}. "
                    f'Respond ONLY with JSON: {{"min": number, "max": number, "suggested": number}}'
                )
                response = client.chat.completions.create(
                    model='gpt-3.5-turbo',
                    messages=[{'role': 'user', 'content': prompt}],
                    max_tokens=100,
                )
                result = json.loads(response.choices[0].message.content.strip())
                return Response({
                    'min': int(result['min']),
                    'max': int(result['max']),
                    'suggested': int(result['suggested']),
                    'method': 'openai',
                })
            except Exception as exc:
                logger.warning('OpenAI price suggestion unavailable: %s', exc)

        base_prices = {
            'textbook': 250,
            'equipment': 600,
            'decor': 200,
            'appliance': 1000,
            'other': 350,
        }
        condition_multipliers = {
            'new': 1.0,
            'like_new': 0.85,
            'good': 0.65,
            'fair': 0.45,
        }
        base = base_prices.get(category, 350)
        mult = condition_multipliers.get(condition, 0.65)
        suggested = max(50, round(base * mult / 50) * 50)
        return Response({
            'min': round(suggested * 0.8),
            'max': round(suggested * 1.2),
            'suggested': suggested,
            'method': 'rule_based_estimate',
        })
