"""Operating permissions and route names for the service."""
from domain import skate_pairs, grind_batches, service_touches, skater_feedback, follow_up_rules, order_windows

ALL = ('admin', 'operator', 'viewer')
TEAM = ('admin', 'operator')
ADMIN = ('admin',)

OPERATIONS = {
    'register-skate-pair': (skate_pairs.register, TEAM),
    'revise-skate-pair': (skate_pairs.revise, TEAM),
    'withdraw-skate-pair': (skate_pairs.withdraw, ADMIN),
    'browse-skate-pair': (skate_pairs.browse, ALL),
    'revisions-skate-pair': (skate_pairs.revisions, TEAM),
    'get-skate-pair': (skate_pairs.current, ALL),
    'skate-inspection-budget': (skate_pairs.evaluate, ALL),
    'register-grind-batch': (grind_batches.register, TEAM),
    'revise-grind-batch': (grind_batches.revise, TEAM),
    'withdraw-grind-batch': (grind_batches.withdraw, ADMIN),
    'browse-grind-batch': (grind_batches.browse, ALL),
    'revisions-grind-batch': (grind_batches.revisions, TEAM),
    'get-grind-batch': (grind_batches.current, ALL),
    'checkout-clock': (grind_batches.evaluate, ALL),
    'register-grind-touch': (service_touches.register, TEAM),
    'revise-grind-touch': (service_touches.revise, TEAM),
    'withdraw-grind-touch': (service_touches.withdraw, ADMIN),
    'browse-grind-touch': (service_touches.browse, ALL),
    'revisions-grind-touch': (service_touches.revisions, TEAM),
    'get-grind-touch': (service_touches.current, ALL),
    'grind-feedback-window': (service_touches.evaluate, ALL),
    'register-grind-feedback': (skater_feedback.register, TEAM),
    'revise-grind-feedback': (skater_feedback.revise, TEAM),
    'withdraw-grind-feedback': (skater_feedback.withdraw, ADMIN),
    'browse-grind-feedback': (skater_feedback.browse, ALL),
    'revisions-grind-feedback': (skater_feedback.revisions, TEAM),
    'get-grind-feedback': (skater_feedback.current, ALL),
    'attribute-grind-batch': (skater_feedback.evaluate, ALL),
    'register-follow-up-rule': (follow_up_rules.register, TEAM),
    'revise-follow-up-rule': (follow_up_rules.revise, TEAM),
    'withdraw-follow-up-rule': (follow_up_rules.withdraw, ADMIN),
    'browse-follow-up-rule': (follow_up_rules.browse, ALL),
    'revisions-follow-up-rule': (follow_up_rules.revisions, TEAM),
    'get-follow-up-rule': (follow_up_rules.current, ALL),
    'recommend-next-skate-check': (follow_up_rules.evaluate, ALL),
    'register-blade-swap': (order_windows.register, TEAM),
    'revise-blade-swap': (order_windows.revise, TEAM),
    'withdraw-blade-swap': (order_windows.withdraw, ADMIN),
    'verify-blade-swap': (order_windows.verify, TEAM),
    'browse-blade-swap': (order_windows.browse, ALL),
    'revisions-blade-swap': (order_windows.revisions, TEAM),
    'get-blade-swap': (order_windows.swap_current, ALL),
    'grind-order-window': (order_windows.evaluate, ALL),
}

# Mutable evidence, revocations and revisions must be checked on every request.
NO_REPLAY = frozenset(OPERATIONS)
