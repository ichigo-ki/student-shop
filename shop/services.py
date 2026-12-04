from abc import ABC, abstractmethod
from decimal import Decimal, ROUND_HALF_UP
import json
import re
import urllib.parse
import urllib.request

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Q

from .models import Order, OrderItem, Product


class ShopRuleError(Exception):
  """Custom domain exception raised when a shop business rule is violated."""


def send_telegram_order_alert(order_id: int) -> None:
  """Sends a Telegram notification to the shopkeeper when a pending order is submitted."""
  bot_token = '9177096289:AAFv6dlu-k523dWPZk6bDwQ_JR4Yl2rZtd4'
  chat_id = '5605089773'

  order = (
      Order.objects.select_related('buyer')
      .prefetch_related('orderitem_set__product')
      .filter(pk=order_id)
      .first()
  )
  if not order:
    return

  item_lines = []
  computed_subtotal = Decimal('0.00')
  for item in order.orderitem_set.all():
    title = item.product.title if item.product else f'Item #{item.product_id}'
    unit_price = (
        item.product.price
        if item.product and item.product.price is not None
        else Decimal('0.00')
    )
    line_total = unit_price * item.quantity
    computed_subtotal += line_total
    item_lines.append(f'• {title} x{item.quantity} ({line_total} KGS)')

  strategy = PricingFactory.get_strategy(computed_subtotal)
  final_total = strategy.calculate_total(computed_subtotal)
  items_text = '\n'.join(item_lines) if item_lines else '• No items listed'
  buyer_name = order.buyer.username if order.buyer else 'Unknown user'

  message = (
      f'🛒 New Pending Order #{order.id}\n'
      f'Student: {buyer_name}\n'
      f'Items:\n{items_text}\n'
      f'Total: {final_total} KGS\n'
      f'Action: Open /manage/ to confirm or cancel.'
  )

  url = f'https://api.telegram.org/bot{bot_token}/sendMessage'
  payload = urllib.parse.urlencode(
      {'chat_id': chat_id, 'text': message}
  ).encode('utf-8')
  req = urllib.request.Request(url, data=payload, method='POST')

  try:
    with urllib.request.urlopen(req, timeout=5) as resp:
      json.loads(resp.read().decode('utf-8'))
  except Exception:
    pass


class AccountService:
  """Handles profile and credential updates for students and staff."""

  USERNAME_PATTERN = re.compile(r'^[A-Za-z0-9_]+$')

  def __init__(self, user):
    self.user = user

  def update_username(self, new_username: str) -> str:
    cleaned = (new_username or '').strip()
    if not cleaned:
      raise ShopRuleError('Username cannot be empty.')

    if cleaned == self.user.username:
      raise ShopRuleError('That is already your current username.')

    if len(cleaned) > 150:
      raise ShopRuleError('Username must be 150 characters or fewer.')

    if not self.USERNAME_PATTERN.fullmatch(cleaned):
      raise ShopRuleError(
          'Username may only contain letters, numbers, and underscores.'
      )

    if (
        User.objects.filter(username__iexact=cleaned)
        .exclude(pk=self.user.pk)
        .exists()
    ):
      raise ShopRuleError('That username is already taken.')

    self.user.username = cleaned
    self.user.save(update_fields=['username'])
    return cleaned


# =========================================================
# 1. ABSTRACTION & POLYMORPHISM: Pricing Strategy Hierarchy
# =========================================================
class PricingStrategy(ABC):
  """Abstract base class defining the contract for order total calculation."""

  @property
  @abstractmethod
  def name(self) -> str:
    """Human-readable label describing the applied pricing rule."""

  @abstractmethod
  def calculate_total(self, subtotal: Decimal) -> Decimal:
    """Return final payable total in KGS after applying strategy rules."""

  def get_discount_amount(self, subtotal: Decimal) -> Decimal:
    """Return the exact KGS discount deducted from the subtotal."""
    subtotal = Decimal(subtotal)
    discount = subtotal - self.calculate_total(subtotal)
    return discount.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class StandardPricing(PricingStrategy):
  """Default pricing strategy for orders below the bulk discount threshold."""

  @property
  def name(self) -> str:
    return 'Standard Pricing'

  def calculate_total(self, subtotal: Decimal) -> Decimal:
    return Decimal(subtotal).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class BulkDiscountPricing(PricingStrategy):
  """Applies a percentage discount when an order reaches the KGS threshold."""

  def __init__(
      self,
      threshold: Decimal = Decimal('800.00'),
      discount_rate: Decimal = Decimal('0.05'),
  ):
    self._threshold = Decimal(threshold)
    self._discount_rate = Decimal(discount_rate)

  @property
  def threshold(self) -> Decimal:
    return self._threshold

  @property
  def discount_rate(self) -> Decimal:
    return self._discount_rate

  @property
  def name(self) -> str:
    percent = int(self._discount_rate * 100)
    return f'Bulk Order Discount ({percent}% off >= {self._threshold} KGS)'

  def calculate_total(self, subtotal: Decimal) -> Decimal:
    subtotal = Decimal(subtotal)
    if subtotal >= self._threshold:
      discounted = subtotal * (Decimal('1.00') - self._discount_rate)
      return discounted.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)
    return subtotal.quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


class PricingFactory:
  """Selects the appropriate PricingStrategy polymorphically based on subtotal."""

  BULK_THRESHOLD = Decimal('800.00')
  BULK_RATE = Decimal('0.05')

  @classmethod
  def get_strategy(cls, subtotal: Decimal) -> PricingStrategy:
    if Decimal(subtotal) >= cls.BULK_THRESHOLD:
      return BulkDiscountPricing(
          threshold=cls.BULK_THRESHOLD, discount_rate=cls.BULK_RATE
      )
    return StandardPricing()


# =========================================================
# 2. INHERITANCE & ENCAPSULATION: Cart & Checkout Services
# =========================================================
class BaseShopService(ABC):
  """Base service encapsulating user ownership and active-cart lookup."""

  def __init__(self, user):
    if not user or not user.is_authenticated:
      raise ShopRuleError('You must be logged in to manage a cart.')
    self._user = user

  @property
  def user(self):
    return self._user

  def _get_active_order(self, create: bool = False):
    if create:
      order, _ = Order.objects.get_or_create(
          buyer=self._user,
          status=Order.STATUS_CART,
          is_completed=False,
      )
      return order
    return Order.objects.filter(
        buyer=self._user,
        status=Order.STATUS_CART,
        is_completed=False,
    ).first()


class CartService(BaseShopService):
  """Encapsulates cart mutations and stock availability validation."""

  def _validate_stock(self, product: Product, desired_qty: int) -> None:
    if product.stock <= 0:
      raise ShopRuleError(f'"{product.title}" is currently out of stock.')
    if desired_qty > product.stock:
      raise ShopRuleError(
          f'Only {product.stock} unit(s) of "{product.title}" left in stock.'
      )

  def add_product(self, product: Product, quantity: int = 1) -> OrderItem:
    if quantity <= 0:
      raise ShopRuleError('Quantity must be at least 1.')

    existing_order = self._get_active_order(create=False)
    existing_item = (
        OrderItem.objects.filter(order=existing_order, product=product).first()
        if existing_order
        else None
    )
    new_qty = (existing_item.quantity if existing_item else 0) + quantity
    self._validate_stock(product, new_qty)

    order = existing_order or self._get_active_order(create=True)
    if existing_item:
      existing_item.quantity = new_qty
      existing_item.save()
      return existing_item

    return OrderItem.objects.create(
        order=order, product=product, quantity=quantity
    )

  def update_quantity(self, item_id: int, delta: int) -> None:
    order = self._get_active_order(create=False)
    if not order:
      raise ShopRuleError('No active cart found.')

    item = OrderItem.objects.filter(pk=item_id, order=order).first()
    if not item:
      raise ShopRuleError('Cart item not found.')

    new_qty = item.quantity + delta
    if new_qty <= 0:
      item.delete()
      return

    self._validate_stock(item.product, new_qty)
    item.quantity = new_qty
    item.save()

  def remove_item(self, item_id: int) -> None:
    order = self._get_active_order(create=False)
    if not order:
      raise ShopRuleError('No active cart found.')
    item = OrderItem.objects.filter(id=item_id, order=order).first()
    if not item:
      raise ShopRuleError('Cart item not found.')
    item.delete()


class CheckoutService(BaseShopService):
  """Handles submitting pending orders and atomically confirming or cancelling them."""

  @transaction.atomic
  def submit_order(self) -> Order:
    """Marks the active cart as pending shopkeeper confirmation without deducting stock yet."""
    order = (
        Order.objects.select_for_update()
        .filter(
            buyer=self._user,
            status=Order.STATUS_CART,
            is_completed=False,
        )
        .first()
    )
    if not order:
      raise ShopRuleError('Your cart is empty.')

    items = list(order.orderitem_set.select_related('product').all())
    if not items:
      raise ShopRuleError('Cannot checkout an empty cart.')

    for item in items:
      if not item.product:
        raise ShopRuleError('One of the items in your cart no longer exists.')
      if item.quantity > item.product.stock:
        raise ShopRuleError(
            f'Insufficient stock for "{item.product.title}" '
            f'(available: {item.product.stock}, requested: {item.quantity}).'
        )

    order.status = Order.STATUS_PENDING_PAYMENT
    order.is_completed = False
    order.save(update_fields=['status', 'is_completed'])
    transaction.on_commit(
        lambda order_id=order.id: send_telegram_order_alert(order_id)
    )
    return order

  @staticmethod
  @transaction.atomic
  def confirm_order(order_id: int) -> Order:
    """Confirms a pending order, deducts product stock atomically, and completes it."""
    order = (
        Order.objects.select_for_update()
        .prefetch_related('orderitem_set__product')
        .filter(pk=order_id)
        .first()
    )
    if not order:
      raise ShopRuleError('Order not found.')

    if order.status == Order.STATUS_COMPLETED or order.is_completed:
      raise ShopRuleError(f'Order #{order.id} is already confirmed.')

    if order.status != Order.STATUS_PENDING_PAYMENT:
      raise ShopRuleError('Only pending orders can be confirmed.')

    items = list(order.orderitem_set.all())
    if not items:
      raise ShopRuleError('Cannot confirm an empty order.')

    product_ids = [item.product_id for item in items if item.product_id]
    locked_products = {
        p.id: p
        for p in Product.objects.select_for_update().filter(id__in=product_ids)
    }

    for item in items:
      product = locked_products.get(item.product_id)
      if not product:
        raise ShopRuleError(
            f'Product for "{item}" no longer exists; cannot confirm order.'
        )
      if item.quantity > product.stock:
        raise ShopRuleError(
            f'Insufficient stock for "{product.title}" '
            f'(available: {product.stock}, requested: {item.quantity}).'
        )

    for item in items:
      product = locked_products[item.product_id]
      product.stock -= item.quantity
      product.save(update_fields=['stock'])

    order.status = Order.STATUS_COMPLETED
    order.is_completed = True
    order.save(update_fields=['status', 'is_completed'])
    return order

  @staticmethod
  @transaction.atomic
  def cancel_order(order_id: int) -> Order:
    """Declines/cancels a pending order without modifying product stock."""
    order = (
        Order.objects.select_for_update()
        .filter(pk=order_id)
        .first()
    )
    if not order:
      raise ShopRuleError('Order not found.')

    if order.status == Order.STATUS_COMPLETED or order.is_completed:
      raise ShopRuleError(
          f'Order #{order.id} is already completed and cannot be cancelled.'
      )

    if order.status == Order.STATUS_CANCELLED:
      raise ShopRuleError(f'Order #{order.id} is already cancelled.')

    if order.status != Order.STATUS_PENDING_PAYMENT:
      raise ShopRuleError('Only pending orders can be cancelled.')

    order.status = Order.STATUS_CANCELLED
    order.is_completed = False
    order.save(update_fields=['status', 'is_completed'])
    return order


class OrderHistoryService(BaseShopService):
  """Retrieves submitted (pending, completed, or cancelled) orders for the authenticated buyer."""

  def get_completed_orders(self):
    return (
        Order.objects.filter(
            buyer=self._user,
            status__in=[
                Order.STATUS_PENDING_PAYMENT,
                Order.STATUS_COMPLETED,
                Order.STATUS_CANCELLED,
            ],
        )
        .prefetch_related('orderitem_set__product')
        .order_by('-created_at', '-id')
    )


# =========================================================
# 3. CATALOG QUERY SERVICE: Filtering & Sorting
# =========================================================
class ProductCatalogService:
  """Encapsulates product catalog filtering (category, search, stock) and sorting."""

  SORT_OPTIONS = {
      'newest': '-created_at',
      'price_asc': 'price',
      'price_desc': '-price',
  }

  def get_products(
      self,
      category=None,
      query: str | None = None,
      in_stock_only: bool = False,
      sort_by: str = 'newest',
  ):
    queryset = Product.objects.select_related('category').all()

    if category is not None:
      queryset = queryset.filter(category=category)

    if query:
      cleaned_query = query.strip()
      if cleaned_query:
        queryset = queryset.filter(
            Q(title__icontains=cleaned_query)
            | Q(description__icontains=cleaned_query)
        )

    if in_stock_only:
      queryset = queryset.filter(stock__gt=0)

    order_field = self.SORT_OPTIONS.get(sort_by, '-created_at')
    return queryset.order_by(order_field, '-id')