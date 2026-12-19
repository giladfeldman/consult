"""Room bookings. See SPEC.md."""
import math
from datetime import datetime, timezone

MAX_HOURS = 8
HOURLY_RATE = 30.0
MEMBER_DISCOUNT = 0.25


def _now():
    return datetime.now(timezone.utc)


def _key(room):
    return room.strip().lower()


class Bookings:
    def __init__(self, rooms):
        self.rooms = {_key(r): r for r in rooms}
        self.bookings = {}
        self.audit = []
        self.members = set()
        self.refunds = {}
        self._next_id = 1

    # ---- creating and changing ---------------------------------------------------------
    def _conflicts(self, room, start, end, ignore=None):
        for bid, b in self.bookings.items():
            if bid == ignore or b["room"] != room:
                continue
            if start < b["end"] and b["start"] < end:
                return True
        return False

    def _check(self, room, start, end, ignore=None):
        if end <= start:
            raise ValueError("end must be after start")
        if (end - start).total_seconds() > MAX_HOURS * 3600:
            raise ValueError("longer than %d hours" % MAX_HOURS)
        if self._conflicts(room, start, end, ignore):
            raise ValueError("conflicts with another booking")

    def book(self, room, start, end, who):
        room = _key(room)
        if room not in self.rooms:
            raise KeyError(room)
        self._check(room, start, end)
        bid = self._next_id
        self._next_id += 1
        self.bookings[bid] = {"room": room, "start": start, "end": end, "who": who}
        self.audit.append((_now(), "book", bid))
        return bid

    def cancel(self, booking_id):
        del self.bookings[booking_id]
        if not self.bookings:
            self._next_id = 1
        self.audit.append((_now(), "cancel", booking_id))

    def move(self, booking_id, new_start, new_end):
        b = self.bookings[booking_id]
        b["start"], b["end"] = new_start, new_end
        self._check(b["room"], new_start, new_end, ignore=booking_id)
        self.audit.append((_now(), "move", booking_id))

    # ---- queries -------------------------------------------------------------------------
    def free_rooms(self, start, end):
        free = [name for key, name in self.rooms.items()
                if not self._conflicts(key, start, end)]
        return sorted(free)

    def usage_hours(self, room):
        total = 0
        for b in self.bookings.values():
            if b["room"] == room:
                total += (b["end"] - b["start"]).seconds // 3600
        return float(total)

    # ---- charges -------------------------------------------------------------------------
    def charge(self, booking_id):
        b = self.bookings[booking_id]
        hours = math.ceil((b["end"] - b["start"]).total_seconds() / 3600)
        price = hours * HOURLY_RATE
        if b["who"] in self.members:
            price = price * (1 - MEMBER_DISCOUNT)
        return price

    def refund(self, booking_id, amount):
        already = self.refunds.get(booking_id, 0.0)
        self.refunds[booking_id] = already + amount
        if self.refunds[booking_id] > self.charge(booking_id):
            raise ValueError("refund exceeds charge")
        self.audit.append((datetime.now(), "refund", booking_id))
        return self.refunds[booking_id]
