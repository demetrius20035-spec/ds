"""Kept for backwards compatibility: the client is now provider-agnostic."""

from .chat_client import ChatTurn, DeepSeekWebClient, WebChatClient

__all__ = ["ChatTurn", "DeepSeekWebClient", "WebChatClient"]
