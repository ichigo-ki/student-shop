from django.contrib.auth.models import User
from django.db import models


class Category(models.Model):
  name = models.CharField(max_length=100, unique=True)
  slug = models.SlugField(max_length=100, unique=True)

  class Meta:
    verbose_name_plural = 'Categories'

  def __str__(self):
    return self.name


class Product(models.Model):
  category = models.ForeignKey(
      Category, related_name='products', on_delete=models.CASCADE
  )
  title = models.CharField(max_length=200)
  description = models.TextField(blank=True)
  price = models.DecimalField(max_digits=10, decimal_places=2)
  stock = models.PositiveIntegerField(default=10)
  image = models.ImageField(upload_to='products/', blank=True, null=True)
  created_at = models.DateTimeField(auto_now_add=True)

  def __str__(self):
    return self.title

  @property
  def is_in_stock(self):
    return self.stock > 0


class Order(models.Model):
  STATUS_CART = 'cart'
  STATUS_PENDING_PAYMENT = 'pending_payment'
  STATUS_COMPLETED = 'completed'
  STATUS_CANCELLED = 'cancelled'

  STATUS_CHOICES = [
      (STATUS_CART, 'In Cart'),
      (STATUS_PENDING_PAYMENT, 'Pending Confirmation'),
      (STATUS_COMPLETED, 'Completed'),
      (STATUS_CANCELLED, 'Cancelled'),
  ]

  buyer = models.ForeignKey(
      User, on_delete=models.CASCADE, related_name='orders'
  )
  created_at = models.DateTimeField(auto_now_add=True)
  status = models.CharField(
      max_length=20, choices=STATUS_CHOICES, default=STATUS_CART
  )
  is_completed = models.BooleanField(default=False)
  telegram_notified = models.BooleanField(default=False)

  def __str__(self):
    return f'Order #{self.id} — {self.buyer.username} ({self.get_status_display()})'

  @property
  def get_subtotal(self):
    return sum(item.get_total for item in self.orderitem_set.all())

  @property
  def get_discount_amount(self):
    from .services import PricingFactory

    subtotal = self.get_subtotal
    strategy = PricingFactory.get_strategy(subtotal)
    return strategy.get_discount_amount(subtotal)

  @property
  def get_cart_total(self):
    from .services import PricingFactory

    subtotal = self.get_subtotal
    strategy = PricingFactory.get_strategy(subtotal)
    return strategy.calculate_total(subtotal)

  @property
  def get_cart_items_count(self):
    return sum(item.quantity for item in self.orderitem_set.all())


class OrderItem(models.Model):
  order = models.ForeignKey(Order, on_delete=models.CASCADE)
  product = models.ForeignKey(Product, on_delete=models.SET_NULL, null=True)
  quantity = models.PositiveIntegerField(default=1)

  def __str__(self):
    product_name = self.product.title if self.product else 'Deleted Product'
    return f'{self.quantity}x {product_name} (Order #{self.order.id})'

  @property
  def get_total(self):
    if self.product:
      return self.product.price * self.quantity
    return 0


class PaymentInfo(models.Model):
  """Stores the shopkeeper's open status, payment QR, card/transfer details, and pickup note."""

  is_open = models.BooleanField(default=True)
  qr_image = models.ImageField(upload_to='payment_qr/', blank=True, null=True)
  card_or_account = models.CharField(max_length=200, blank=True)
  instructions = models.TextField(
      blank=True,
      default=(
          'Scan the QR code or transfer to the card/account shown, include your'
          ' Order # if possible, and come to the shopkeeper’s room to pick up'
          ' your order (or pay in cash).'
      ),
  )
  updated_at = models.DateTimeField(auto_now=True)

  def __str__(self):
    return 'Shop Payment Details'

  @classmethod
  def get_solo(cls):
    obj, _ = cls.objects.get_or_create(pk=1)
    return obj