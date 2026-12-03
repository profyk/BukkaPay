from app.core.state_machine import machine

# confirmed  = customer's money taken into payout-in-transit
# submitted  = the rail accepted our instruction (idempotency key)
# processing = the rail says it's on the way
# paid       = delivered; in-transit settled to the rail's float
# failed / returned → reversed: money back in the customer's wallet
PAYOUT = machine("payout", {
    "quoted": {"confirmed", "pending_approval", "expired", "cancelled"},
    # merchant payouts: a staff request waits for the owner (no money moved yet)
    "pending_approval": {"confirmed", "rejected", "cancelled"},
    # money taken into in-transit; large merchant payouts wait for BukkaPay's review
    "confirmed": {"submitted", "failed", "under_review"},
    "under_review": {"confirmed", "rejected"},
    "submitted": {"processing", "paid", "failed"},
    "processing": {"paid", "failed"},
    "paid": {"returned"},
    "failed": {"reversed"},
    "returned": {"reversed"},
}, terminal={"expired", "cancelled", "reversed", "rejected"})
