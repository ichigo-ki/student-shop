import re
from django import forms
from django.contrib.auth.forms import UserCreationForm
from django.contrib.auth.models import User
from .models import Product


class StudentRegistrationForm(UserCreationForm):
  first_name = forms.CharField(
      max_length=100,
      required=True,
      error_messages={'required': 'First name is required.'},
  )
  last_name = forms.CharField(
      max_length=100,
      required=True,
      error_messages={'required': 'Last name is required.'},
  )

  class Meta:
    model = User
    fields = ('username', 'first_name', 'last_name')

  def __init__(self, *args, **kwargs):
    super().__init__(*args, **kwargs)
    self.fields['username'].help_text = ''
    self.fields['username'].widget.attrs['placeholder'] = 'Enter your username'
    self.fields['first_name'].widget.attrs['placeholder'] = 'Enter your first name'
    self.fields['last_name'].widget.attrs['placeholder'] = 'Enter your last name'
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

  def clean_first_name(self):
    first_name = self.cleaned_data.get('first_name', '').strip()
    if not first_name:
      raise forms.ValidationError('First name is required.')
    return first_name

  def clean_last_name(self):
    last_name = self.cleaned_data.get('last_name', '').strip()
    if not last_name:
      raise forms.ValidationError('Last name is required.')
    return last_name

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