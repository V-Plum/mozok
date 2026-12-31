"""Mozok's agent as a conversation agent: any voice assistant of Home Assistant can talk to it.

Home Assistant hears and speaks; Mozok gets the text and answers with a short one. Actions that need consent still wait
for it in the Mozok window: a voice does not prove who is speaking.
"""

from __future__ import annotations

from typing import Literal

from homeassistant.components import conversation
from homeassistant.const import MATCH_ALL
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, intent
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from . import unwanted
from .client import CannotConnect, MozokError
from .coordinator import MozokConfigEntry
from .entity import MozokEntity

SILENT = {"uk": "Mozok зараз не відповідає.", "en": "Mozok is not answering right now."}


async def async_setup_entry(hass: HomeAssistant, entry: MozokConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Only for a device of the full level: a question is a turn of the agent."""
    one = MozokAgent(entry, "agent")
    if one.unique_id not in unwanted(entry):
        async_add_entities([one])


class MozokAgent(MozokEntity, conversation.ConversationEntity):
    """One question, one short answer; the conversation itself lives in Mozok."""

    @property
    def supported_languages(self) -> list[str] | Literal["*"]:
        """Whatever the agent understands."""
        return MATCH_ALL

    async def _async_handle_message(
        self, user_input: conversation.ConversationInput, chat_log: conversation.ChatLog
    ) -> conversation.ConversationResult:
        device = dr.async_get(self.hass).async_get(user_input.device_id) if user_input.device_id else None
        name = (device.name_by_user or device.name) if device else None
        answer = intent.IntentResponse(language=user_input.language)
        try:
            text = await self.link.client.ask(user_input.text, name or "Home Assistant")
        except MozokError as err:
            silent = SILENT["uk" if user_input.language.startswith("uk") else "en"]
            text = silent if isinstance(err, CannotConnect) else str(err)
            answer.async_set_error(intent.IntentResponseErrorCode.FAILED_TO_HANDLE, text)
        else:
            answer.async_set_speech(text)
        chat_log.async_add_assistant_content_without_tools(conversation.AssistantContent(agent_id=user_input.agent_id, content=text))
        return conversation.ConversationResult(response=answer, conversation_id=chat_log.conversation_id)
