"""Wipe one lead (chat history, bookings and profile) so a phone can start fresh for demos/recordings."""
from db import SessionLocal
from models import Booking, Message, User


def reset_lead(db, user_id: int) -> bool:
    user = db.query(User).filter(User.id == user_id).first()
    if not user:
        return False
    db.query(Booking).filter(Booking.user_id == user_id).delete(synchronize_session=False)
    db.query(Message).filter(Message.user_id == user_id).delete(synchronize_session=False)
    db.delete(user)
    db.commit()
    return True


def reset_by_phone(phone: str) -> bool:
    db = SessionLocal()
    try:
        user = db.query(User).filter(User.platform_user_id == phone).first()
        return reset_lead(db, user.id) if user else False
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()
