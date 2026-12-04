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

# ====================== SETTINGS ======================
BOT_TOKEN = "9028571781:AAGlnypezt5UBXurBie3AQInXP8R3pEnQbQ"
ADMIN_ID = 8565157938
# ======================================================

logging.basicConfig(level=logging.INFO)
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher(storage=MemoryStorage())

orders = {}


class Order(StatesGroup):
    waiting_receipt = State()
    waiting_order_details = State()


class AdminSend(StatesGroup):
    waiting_product = State()


def get_main_keyboard():
    builder = ReplyKeyboardBuilder()
    builder.button(text="📤 Send Receipt")
    builder.adjust(1)
    return builder.as_markup(resize_keyboard=True)


@dp.message(Command("start"))
async def cmd_start(message: Message, state: FSMContext):
    await state.clear()
    await message.answer(
        "Hello!\n\n"
        "Purchases are made in the mini-app.\n"
        "After payment, press the button below and send your receipt.",
        reply_markup=get_main_keyboard()
    )


@dp.message(F.text == "📤 Send Receipt")
async def ask_receipt(message: Message, state: FSMContext):
    await state.set_state(Order.waiting_receipt)
    await message.answer(
        "Please send a photo or PDF of your payment receipt.",
        reply_markup=ReplyKeyboardRemove()
    )


@dp.message(Order.waiting_receipt, F.photo | F.document)
async def receive_receipt(message: Message, state: FSMContext):
    user_id = message.from_user.id

    if message.photo:
        file_id = message.photo[-1].file_id
        file_type = "photo"
    else:
        mime = message.document.mime_type or ""
        if not (mime.startswith("image/") or mime == "application/pdf"):
            await message.answer("Please send a photo or PDF receipt.")
            return
        file_id = message.document.file_id
        file_type = "document"

    await state.update_data(
        file_id=file_id,
        file_type=file_type,
        username=message.from_user.username or "no_username",
        full_name=message.from_user.full_name
    )

    await state.set_state(Order.waiting_order_details)
    await message.answer(
        "Receipt received.\n\n"
        "Now write what you ordered.\n"
        "Example:\n"
        "10 USA\n"
        "5 Turkey + 3 UAE\n"
        "2 Canada"
    )


@dp.message(Order.waiting_receipt)
async def wrong_content(message: Message):
    await message.answer("Please send a photo or PDF file of the receipt.")


@dp.message(Order.waiting_order_details)
async def receive_order_details(message: Message, state: FSMContext):
    if not message.text:
        await message.answer("Please write the order details as text.")
        return

    data = await state.get_data()
    user_id = message.from_user.id
    order_text = message.text.strip()

    orders[user_id] = {
        "file_id": data["file_id"],
        "file_type": data["file_type"],
        "username": data["username"],
        "full_name": data["full_name"],
        "order_details": order_text,
        "status": "pending"
    }

    # Send to admin
    builder = InlineKeyboardBuilder()
    builder.button(text="✅ Approve", callback_data=f"approve:{user_id}")
    builder.button(text="❌ Reject", callback_data=f"reject:{user_id}")
    builder.adjust(2)

    caption = (
        f"🧾 <b>New receipt</b>\n\n"
        f"From: {data['full_name']}\n"
        f"Username: @{data['username']}\n"
        f"ID: <code>{user_id}</code>\n\n"
        f"<b>Order:</b>\n{order_text}"
    )

    try:
        if data["file_type"] == "photo":
            await bot.send_photo(
                chat_id=ADMIN_ID,
                photo=data["file_id"],
                caption=caption,
                parse_mode="HTML",
                reply_markup=builder.as_markup()
            )
        else:
            await bot.send_document(
                chat_id=ADMIN_ID,
                document=data["file_id"],
                caption=caption,
                parse_mode="HTML",
                reply_markup=builder.as_markup()
            )
    except Exception as e:
        await message.answer("Error sending receipt to admin. Please try again later.")
        logging.error(f"Failed to send to admin: {e}")
        return

    await message.answer(
        f"✅ Receipt and order details received!\n\n"
        f"Your order:\n{order_text}\n\n"
        f"Please wait for admin verification.",
        reply_markup=get_main_keyboard()
    )
    await state.clear()


@dp.callback_query(F.data.startswith("approve:"))
async def approve_order(callback: CallbackQuery, state: FSMContext):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Access denied", show_alert=True)
        return

    user_id = int(callback.data.split(":")[1])

    if user_id not in orders or orders[user_id]["status"] != "pending":
        await callback.answer("This order has already been processed", show_alert=True)
        return

    orders[user_id]["status"] = "waiting_product"
    await state.set_state(AdminSend.waiting_product)
    await state.update_data(target_user_id=user_id)

    order_details = orders[user_id].get("order_details", "—")

    new_caption = (callback.message.caption or "") + "\n\n⏳ <b>Waiting for product from you</b>"
    await callback.message.edit_caption(
        caption=new_caption,
        parse_mode="HTML",
        reply_markup=None
    )

    await callback.message.answer(
        f"Send the product to user <code>{user_id}</code>\n\n"
        f"<b>Order:</b> {order_details}\n\n"
        f"You can send:\n"
        f"• Text (logins/passwords, account data)\n"
        f"• File\n"
        f"• Photo\n\n"
        f"Just send it as the next message.",
        parse_mode="HTML"
    )
    await callback.answer()


@dp.message(AdminSend.waiting_product, F.from_user.id == ADMIN_ID)
async def admin_send_product(message: Message, state: FSMContext):
    data = await state.get_data()
    target_user_id = data.get("target_user_id")

    if not target_user_id:
        await message.answer("Error: user not found.")
        await state.clear()
        return

    if target_user_id not in orders or orders[target_user_id]["status"] != "waiting_product":
        await message.answer("This order has already been processed or expired.")
        await state.clear()
        return

    order_details = orders[target_user_id].get("order_details", "")

    try:
        header = f"✅ Payment confirmed!\n\nYour order: {order_details}\n\n"

        if message.text:
            await bot.send_message(
                chat_id=target_user_id,
                text=header + message.text
            )
        elif message.document:
            await bot.send_document(
                chat_id=target_user_id,
                document=message.document.file_id,
                caption=header + "Here is your product:"
            )
        elif message.photo:
            await bot.send_photo(
                chat_id=target_user_id,
                photo=message.photo[-1].file_id,
                caption=header + "Here is your product:"
            )
        elif message.video:
            await bot.send_video(
                chat_id=target_user_id,
                video=message.video.file_id,
                caption=header + "Here is your product:"
            )
        else:
            await message.answer("This message type is not supported. Send text, file or photo.")
            return

        orders[target_user_id]["status"] = "completed"
        await message.answer(f"✅ Product successfully sent to user {target_user_id}")

    except Exception as e:
        await message.answer(f"⚠️ Failed to send product:\n{e}")
        logging.error(f"Error sending product: {e}")
        return

    await state.clear()


@dp.callback_query(F.data.startswith("reject:"))
async def reject_order(callback: CallbackQuery):
    if callback.from_user.id != ADMIN_ID:
        await callback.answer("Access denied", show_alert=True)
        return

    user_id = int(callback.data.split(":")[1])

    if user_id not in orders or orders[user_id]["status"] != "pending":
        await callback.answer("This order has already been processed", show_alert=True)
        return

    orders[user_id]["status"] = "rejected"

    try:
        await bot.send_message(
            chat_id=user_id,
            text="❌ Receipt rejected.\nPlease check your payment or contact support."
        )
    except Exception:
        pass

    new_caption = (callback.message.caption or "") + "\n\n❌ <b>REJECTED</b>"
    await callback.message.edit_caption(
        caption=new_caption,
        parse_mode="HTML",
        reply_markup=None
    )
    await callback.answer("Order rejected")


async def main():
    print("Bot started...")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())

