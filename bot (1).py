import asyncio
import logging
from aiogram import Bot, Dispatcher, F
from aiogram.types import Message, CallbackQuery
from aiogram.filters import Command
from aiogram.utils.keyboard import InlineKeyboardBuilder, ReplyKeyboardBuilder
from aiogram.fsm.context import FSMContext
from aiogram.fsm.state import State, StatesGroup
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.types import ReplyKeyboardRemove

# ====================== НАСТРОЙКИ ======================
BOT_TOKEN = "9028571781:AAGlnypezt5UBXurBie3AQInXP8R3pEnQbQ"
ADMIN_ID = 8565157938
# =======================================================

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

# Хранилище заявок
orders = {}  # {user_id: {"file_id": ..., "file_type": ..., "username": ..., "status": "pending"}}


class Order(StatesGroup):
    waiting_receipt = State()


class AdminSend(StatesGroup):
    waiting_product = State()  # админ должен отправить товар


# ========== КЛАВИАТУРЫ ==========

def get_main_keyboard():
    builder = ReplyKeyboardBuilder()
    builder.button(text="📤 Скинуть чек")
    builder.adjust(1)
    return builder.as_markup(resize_keyboard=True)


# ========== КОМАНДЫ ==========

@dp.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Привет!\n\n"
        "Покупка происходит в мини-приложении.\n"
        "После оплаты нажми кнопку ниже и отправь чек.",
        reply_markup=get_main_keyboard()
    )


@dp.message(F.text == "📤 Скинуть чек")
async def ask_receipt(message: Message, state: FSMContext):
    await state.set_state(Order.waiting_receipt)
    await message.answer(
        "Отправь фото или PDF-чек оплаты.\n"
        "После проверки администратор вышлет тебе товар.",
        reply_markup=ReplyKeyboardRemove()
    )


@dp.message(Order.waiting_receipt, F.photo | F.document)
async def receive_receipt(message: Message, state: FSMContext):
    user_id = message.from_user.id
    username = message.from_user.username or "без_username"
    full_name = message.from_user.full_name

    if message.photo:
        file_id = message.photo[-1].file_id
        file_type = "photo"
    else:
        mime = message.document.mime_type or ""
        if not (mime.startswith("image/") or mime == "application/pdf"):
            await message.answer("Пожалуйста, отправь фото или PDF-чек.")
            return
        file_id = message.document.file_id
        file_type = "document"

    orders[user_id] = {
        "file_id": file_id,
        "file_type": file_type,
        "username": username,
        "full_name": full_name,
        "status": "pending"
    }

    # Кнопки для админа
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Подтвердить", callback_data=f"approve:{user_id}")
    builder.button(text="❌ Отклонить", callback_data=f"reject:{user_id}")
    builder.adjust(2)

    caption = (
        f"🧾 <b>Новый чек</b>\n\n"
        f"От: {full_name}\n"
        f"Username: @{username}\n"
        f"ID: <code>{user_id}</code>"
    )

    try:
        if file_type == "photo":
            await bot.send_photo(
                chat_id=ADMIN_ID,
                photo=file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=builder.as_markup()
            )
        else:
            await bot.send_document(
                chat_id=ADMIN_ID,
                document=file_id,
                caption=caption,
                parse_mode="HTML",
                reply_markup=builder.as_markup()
            )
    except Exception as e:
        await message.answer("Ошибка при отправке чека администратору. Попробуй позже.")
        logging.error(f"Не удалось отправить админу: {e}")
        return

    await message.answer(
        "✅ Чек получен! Ожидай проверки.",
        reply_markup=get_main_keyboard()
    )
    await state.clear()


@dp.message(Order.waiting_receipt)
async def wrong_content(message: Message):
    await message.answer("Пожалуйста, отправь именно фото или PDF-файл чека.")


# ========== ОБРАБОТКА КНОПОК АДМИНА ==========

@dp.callback_query(F.data.startswith("approve:"))
async def approve_order(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return

    user_id = int(callback.data.split(":")[1])

    if user_id not in orders or orders[user_id]["status"] != "pending":
        await callback.answer("Эта заявка уже обработана", show_alert=True)
        return

    orders[user_id]["status"] = "waiting_product"

    # Сохраняем, кому нужно отправить товар
    await state.set_state(AdminSend.waiting_product)
    await state.update_data(target_user_id=user_id)

    new_caption = (callback.message.caption or "") + "\n\n⏳ <b>Ожидает товар от тебя</b>"
    await callback.message.edit_caption(
        caption=new_caption,
        parse_mode="HTML",
        reply_markup=None
    )

    await callback.message.answer(
        f"Теперь отправь товар пользователю <code>{user_id}</code>.\n\n"
        f"Можешь отправить:\n"
        f"• Текст (логин/пароль, данные аккаунта и т.д.)\n"
        f"• Файл (любой документ)\n"
        f"• Фото\n\n"
        f"Просто пришли это сообщение следующим.",
        parse_mode="HTML"
    )
    await callback.answer()


@dp.message(AdminSend.waiting_product, F.from_user.id == ADMIN_ID)
async def admin_send_product(message: Message, state: FSMContext):
    data = await state.get_data()
    target_user_id = data.get("target_user_id")

    if not target_user_id:
        await message.answer("Ошибка: не найден пользователь.")
        await state.clear()
        return

    if target_user_id not in orders or orders[target_user_id]["status"] != "waiting_product":
        await message.answer("Эта заявка уже обработана или устарела.")
        await state.clear()
        return

    try:
        # Пересылаем всё, что прислал админ
        if message.text:
            await bot.send_message(
                chat_id=target_user_id,
                text=f"✅ Оплата подтверждена!\n\n{message.text}"
            )
        elif message.document:
            await bot.send_document(
                chat_id=target_user_id,
                document=message.document.file_id,
                caption="✅ Оплата подтверждена! Вот твой товар:"
            )
        elif message.photo:
            await bot.send_photo(
                chat_id=target_user_id,
                photo=message.photo[-1].file_id,
                caption="✅ Оплата подтверждена! Вот твой товар:"
            )
        elif message.video:
            await bot.send_video(
                chat_id=target_user_id,
                video=message.video.file_id,
                caption="✅ Оплата подтверждена! Вот твой товар:"
            )
        else:
            await message.answer("Этот тип сообщения пока не поддерживается. Отправь текст, файл или фото.")
            return

        orders[target_user_id]["status"] = "completed"
        await message.answer(f"✅ Товар успешно отправлен пользователю {target_user_id}")

    except Exception as e:
        await message.answer(f"⚠️ Не удалось отправить товар:\n{e}")
        logging.error(f"Ошибка отправки товара: {e}")
        return

    await state.clear()


@dp.callback_query(F.data.startswith("reject:"))
async def reject_order(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Нет доступа", show_alert=True)
        return

    user_id = int(callback.data.split(":")[1])

    if user_id not in orders or orders[user_id]["status"] != "pending":
        await callback.answer("Эта заявка уже обработана", show_alert=True)
        return

    orders[user_id]["status"] = "rejected"

    try:
        await bot.send_message(
            chat_id=user_id,
            text="❌ Чек отклонён.\nПроверь платёж или напиши в поддержку."
        )
    except Exception:
        pass

    new_caption = (callback.message.caption or "") + "\n\n❌ <b>ОТКЛОНЕНО</b>"
    await callback.message.edit_caption(
        caption=new_caption,
        parse_mode="HTML",
        reply_markup=None
    )
    await callback.answer("Заявка отклонена")


# ========== ЗАПУСК ==========

async def main():
    print("Бот запущен...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
