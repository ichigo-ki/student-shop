from django.urls import path
from . import auth_views, views

app_name = 'shop'

urlpatterns = [
    # Storefront & shopping routes
    path('', views.welcome, name='home'),
    path('shop/', views.home, name='product_list'),
    path(
        'category/<slug:category_slug>/',
        views.home,
        name='product_list_by_category',
    ),
    path('product/<int:pk>/', views.product_detail, name='product_detail'),
    path('cart/', views.cart_detail, name='cart_detail'),
    path('cart/add/<int:pk>/', views.add_to_cart, name='add_to_cart'),
    path(
        'cart/update/<int:item_id>/',
        views.update_cart_quantity,
        name='update_cart_quantity',
    ),
    path(
        'cart/remove/<int:item_id>/',
        views.remove_from_cart,
        name='remove_from_cart',
    ),
    path('checkout/', views.checkout, name='checkout'),
    path('orders/', views.order_history, name='order_history'),
    path('account/', views.account_settings, name='account_settings'),
    # Auth & shop-owner management routes
    path('register/', auth_views.register_view, name='register'),
    path('login/', auth_views.StudentLoginView.as_view(), name='login'),
    path('logout/', auth_views.StudentLogoutView.as_view(), name='logout'),
    path('manage/', auth_views.manage_products, name='manage_products'),
    path(
        'manage/stock/bulk/',
        views.bulk_update_stock,
        name='bulk_update_stock',
    ),
    path(
        'manage/stock/<int:pk>/',
        auth_views.update_product_stock,
        name='update_product_stock',
    ),
    path(
        'manage/edit/<int:pk>/',
        auth_views.edit_product,
        name='edit_product',
    ),
    path(
        'manage/delete/<int:pk>/',
        auth_views.delete_product,
        name='delete_product',
    ),
    path(
        'manage/orders/<int:order_id>/confirm/',
        auth_views.confirm_order,
        name='confirm_order',
    ),
    path(
        'manage/orders/<int:order_id>/cancel/',
        auth_views.cancel_order,
        name='cancel_order',
    ),
    path(
        'manage/payment-info/',
        auth_views.update_payment_info,
        name='update_payment_info',
    ),
]