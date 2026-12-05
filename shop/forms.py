import re
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from .models import Product


class StudentRegistrationForm(UserCreationForm):
  first_name = forms.CharField(max_length=100, required=False)
  last_name = forms.CharField(max_length=100, required=False)

  class Meta:
    model = User
    fields = ('username', 'first_name', 'last_name')

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.fields['username'].help_text = ''
    self.fields['username'].widget.attrs['placeholder'] = 'Enter your username'
    self.fields['password1'].help_text = ''
    self.fields['password2'].help_text = ''

  def clean_username(self):
    username = self.cleaned_data.get('username', '').strip()

    if not re.fullmatch(r'[A-Za-z0-9_]+', username):
      raise forms.ValidationError(
          'Username can only contain letters, digits, and underscores (_).'
      )

    if User.objects.filter(username__iexact=username).exists():
      raise forms.ValidationError(
          'This username is already taken, so enter another one.'
      )

    return username

  def save(self, commit=True):
    user = super().save(commit=False)
    user.first_name = self.cleaned_data['first_name']
    user.last_name = self.cleaned_data['last_name']
    user.is_staff = False  # Regular students are never staff by default
    if commit:
      user.save()
    return user


class ProductManageForm(forms.ModelForm):

  class Meta:
    model = Product
    fields = ('category', 'title', 'description', 'price', 'stock', 'image')

    def save(self, commit=True):
        product = super().save(commit=False)
        if commit:
            product.save()
            self.save_m2m()
            self._optimize_product_image(product)
        return product

    def _optimize_product_image(self, product):
        if not product.image or not getattr(product.image, 'path', None):
            return
        try:
            from PIL import Image, ImageOps
            img_path = product.image.path
            with Image.open(img_path) as img:
                img = ImageOps.exif_transpose(img)
                max_side = 1200
                w, h = img.size
                resized = False
                if max(w, h) > max_side:
                    if w >= h:
                        new_w = max_side
                        new_h = max(1, int(h * (max_side / w)))
                    else:
                        new_h = max_side
                        new_w = max(1, int(w * (max_side / h)))
                    img = img.resize((new_w, new_h), Image.Resampling.LANCZOS)
                    resized = True

                fmt = (img.format or 'JPEG').upper()
                if fmt in ('JPEG', 'JPG'):
                    if img.mode not in ('RGB', 'L'):
                        img = img.convert('RGB')
                    img.save(img_path, format='JPEG', quality=85, optimize=True)
                elif fmt == 'PNG' and resized:
                    img.save(img_path, format='PNG', optimize=True)
                elif fmt == 'WEBP':
                    img.save(img_path, format='WEBP', quality=85, method=4)
        except Exception:
            pass