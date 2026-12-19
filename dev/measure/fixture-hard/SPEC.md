# Booking service: specification

`booking.py` manages room bookings for a small meeting-room service.

## Names and time
1. Room names are case-insensitive everywhere: "Blue" and "blue" are the same room.
2. Every timestamp the module stores or compares is timezone-aware UTC.
3. A booking covers the half-open interval [start, end). Two bookings conflict only if their
   intervals overlap; a booking that ends at 10:00 does not conflict with one that starts at 10:00.

## Bookings
4. `book(room, start, end, who)` creates a booking and returns its id. It raises `ValueError` if
   `end <= start`, if the booking is longer than `MAX_HOURS` hours, or if it conflicts with an
   existing booking of the same room.
5. Booking ids are positive integers, increasing, and never reused, even after a cancellation.
6. `cancel(booking_id)` removes the booking. Cancelling an id that does not exist raises
   `KeyError`. Cancelling twice is an error the second time.
7. Every successful change (book, cancel, move) appends exactly one entry to `self.audit`, a list
   of `(utc_timestamp, action, booking_id)` tuples.
8. `move(booking_id, new_start, new_end)` changes a booking's time under the same rules as
   `book` (a booking never conflicts with itself). If the move is refused, the booking is unchanged.

## Queries
9. `free_rooms(start, end)` returns, sorted alphabetically, the names of the rooms with no booking
   that conflicts with [start, end).
10. `usage_hours(room)` returns the total booked hours of a room, as a float.

## Charges
11. `charge(booking_id)` returns the price: `HOURLY_RATE` per started hour (a booking of 1h01m is
    charged 2 hours). Bookings made by a member (`who` in `self.members`) get `MEMBER_DISCOUNT`
    off the whole price.
12. `refund(booking_id, amount)` records a refund. The total refunded for a booking may never exceed
    its charge; a refund that would exceed it raises `ValueError` and records nothing.
