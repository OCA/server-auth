"""Extend the authorization server with optional client approval policies."""

from . import models
from . import controllers
from .hooks import post_init_hook, uninstall_hook
