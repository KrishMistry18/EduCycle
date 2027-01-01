"""Custom DRF object-level permissions enforcing server-side ownership."""
from rest_framework import permissions


class IsSellerOrReadOnly(permissions.BasePermission):
    """Allow safe reads to anyone; writes only to the item's seller or staff."""

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        return bool(
            request.user
            and request.user.is_authenticated
            and (obj.seller_id == request.user.id or request.user.is_staff)
        )


class IsReviewOwnerOrReadOnly(permissions.BasePermission):
    """Allow safe reads to anyone; edits/deletes only to the review author or staff."""

    def has_object_permission(self, request, view, obj):
        if request.method in permissions.SAFE_METHODS:
            return True
        return bool(
            request.user
            and request.user.is_authenticated
            and (obj.user_id == request.user.id or request.user.is_staff)
        )


class IsOrderParticipant(permissions.BasePermission):
    """Only buyer, seller, or staff may view an order."""

    def has_object_permission(self, request, view, obj):
        return bool(
            request.user
            and request.user.is_authenticated
            and (request.user.id in (obj.buyer_id, obj.seller_id) or request.user.is_staff)
        )


class IsSelfOrStaff(permissions.BasePermission):
    """Only the account owner or staff may view/modify a user object."""

    def has_object_permission(self, request, view, obj):
        return bool(
            request.user
            and request.user.is_authenticated
            and (obj.id == request.user.id or request.user.is_staff)
        )
