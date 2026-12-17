from django.conf import settings
from django.core.management.base import BaseCommand
import vk_api
from vk_api.bot_longpoll import VkBotEventType, VkBotLongPoll

from community.vk_bot import handle_vk_message


class Command(BaseCommand):
    help = "Запускает интерактивного бота ВКонтакте локально через Long Poll."

    def handle(self, *args, **options):
        token = getattr(settings, "VK_BOT_TOKEN", "")
        group_id = getattr(settings, "VK_GROUP_ID", "")

        if not token or not group_id:
            self.stderr.write(self.style.ERROR("Укажите VK_BOT_TOKEN и VK_GROUP_ID в файле .env!"))
            return

        vk_session = vk_api.VkApi(token=token)
        longpoll = VkBotLongPoll(vk_session, int(group_id))
        self.stdout.write(self.style.SUCCESS("VK-бот ДАС (Long Poll) запущен! Ожидание сообщений..."))

        for event in longpoll.listen():
            if event.type != VkBotEventType.MESSAGE_NEW or not event.from_user:
                continue
            msg = event.obj.message
            handle_vk_message(msg["from_id"], msg["peer_id"], msg.get("text", ""))