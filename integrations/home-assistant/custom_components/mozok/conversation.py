"""Mozok's agent as a conversation agent: any voice assistant of Home Assistant can talk to it.

Home Assistant hears and speaks; Mozok gets the text and answers with a short one. Actions that need consent still wait
for it in the Mozok window: a voice does not prove who is speaking. Off until someone chooses in the options who may
ask: only administrators of Home Assistant, or everyone who can use its assistant, voice devices and access from outside included.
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
from .const import AGENT_ALL, CONF_AGENT
from .coordinator import MozokConfigEntry
from .entity import MozokEntity

ADMINS = {"uk": "Говорити з Mozok тут можуть лише адміністратори Home Assistant.", "en": "Only administrators of Home Assistant can talk to Mozok here."}
SILENT = {"uk": "Mozok зараз не відповідає.", "en": "Mozok is not answering right now."}


async def async_setup_entry(hass: HomeAssistant, entry: MozokConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback) -> None:
    """Only for a device that may ask (level Questions or Full), and only when turned on: a question is a turn of the agent."""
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
        lang = "uk" if user_input.language.startswith("uk") else "en"
        user = await self.hass.auth.async_get_user(user_input.context.user_id) if user_input.context.user_id else None
        try:
            if self.link.entry.options.get(CONF_AGENT) != AGENT_ALL and not (user and user.is_admin):
                raise MozokError(ADMINS[lang])
            # Who asked goes into the journal of Mozok.
            text = await self.link.client.ask(user_input.text, ", ".join(x for x in (user.name if user else None, name or "Home Assistant") if x))
        except MozokError as err:
            text = SILENT[lang] if isinstance(err, CannotConnect) else str(err)
            answer.async_set_error(intent.IntentResponseErrorCode.FAILED_TO_HANDLE, text)
        else:
            answer.async_set_speech(text)
        chat_log.async_add_assistant_content_without_tools(conversation.AssistantContent(agent_id=user_input.agent_id, content=text))
        return conversation.ConversationResult(response=answer, conversation_id=chat_log.conversation_id)
