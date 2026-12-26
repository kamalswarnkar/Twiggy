"""The model proposes food. Only this controller can approve state transitions."""
import re
from datetime import UTC, datetime

from .intent import HINGLISH, NO, YES, clean, normalize_hinglish, parse
from .planner import options, plan
from .provider import Failure


def summary(cart):
    lines = [f"{item['quantity']} × {item['name']} (₹{item['subtotal']})" for item in cart["items"]]
    return ", ".join(lines) + f". Total ₹{cart['total']}, ETA {cart['eta_minutes']} minutes."


class Turn:
    def __init__(self, tools, provider, messages, pending, order_id, emit):
        self.tools = tools
        self.call = tools.call
        self.provider = provider
        self.messages = messages
        self.previous = pending
        self.pending = {}
        self.order_id = str(order_id) if order_id else None
        self.emit = emit
        self.usage = []
        self.prefix = ""
        self.hinglish = None
        self.intro = None

    async def preview(self, ack=False):
        data = await self.call("preview_order", high_value_ack=ack)
        token = data.pop("confirmation_id")
        high = data["requires_extra_approval"]
        self.pending = {
            "stage": "HIGH_VALUE" if high else "FINAL", "token": token,
            "version": data["version"], "expires": data["expires_at"],
        }
        self.emit("preview_ready", **data)
        prompt = ("Do you separately approve this amount above ₹2,000?" if high
                  else "Place this simulated order?")
        if self.hinglish:
            prompt = ("₹2,000 se zyada hai. Pehle amount approve karein?" if high
                      else "Kya yeh simulated order place karoon?")
        return summary(data) + " " + prompt

    async def approve(self):
        prior = self.previous
        stage = prior.get("stage")
        if not stage:
            return "There’s no pending approval. What would you like to order?"
        if stage == "CANCEL":
            order = await self.call("cancel_order", order_id=prior["order"])
            self.emit("status_update", **order)
            return f"Order {order['order_id']} is cancelled."
        if stage == "ALTERNATIVE":
            return await self.select(0)
        if stage in {"OPTIONS", "LIMITS"}:
            self.pending = prior
            return "Which dish would you like?"
        if stage == "BUDGET":
            cart = await self.call("view_cart")
            if cart["version"] != prior["version"]:
                return "The cart changed. Please review it before changing the budget."
            changed = await self.call(
                "set_order_constraints", budget_override=prior["total"], acknowledge_budget=True,
                expected_version=cart["version"],
            )
            return await self.mutate(changed, prior["tool"], prior["args"])
        if datetime.fromisoformat(prior["expires"]) <= datetime.now(UTC):
            return "Your preview expired. Ask for a fresh preview."
        if stage == "HIGH_VALUE":
            cart = await self.call("view_cart")
            if cart["version"] != prior["version"]:
                return "Your cart changed. Ask for a fresh preview."
            return await self.preview(ack=True)
        if stage != "FINAL":
            raise Failure("STALE_APPROVAL", "Please request another preview.")
        order = await self.call("place_order", confirmation_id=prior["token"])
        self.order_id = order["order_id"]
        self.emit("order_placed", **order)
        self.emit("cart_updated", items=[], total=0)
        return f"Order {self.order_id} placed. " + summary(order)

    async def select(self, index):
        prior = self.previous
        cart = await self.call("view_cart")
        if cart["version"] != prior["version"]:
            return "Your cart changed. Please request fresh options."
        if index >= len(prior["ids"]):
            self.pending = prior
            return "Which of the listed dishes would you like?"
        args = {**prior["limits"], "quantity": prior["quantity"]}
        if prior["old"]:
            return await self.mutate(cart, "replace_cart_item", {
                **args, "old_dish_id": prior["old"], "new_dish_id": prior["ids"][index],
            })
        return await self.mutate(cart, "add_to_cart", {**args, "dish_id": prior["ids"][index]})

    async def mutate(self, cart, tool, args):
        try:
            changed = await self.call(tool, **args, expected_version=cart["version"])
        except Failure as exc:
            if exc.code != "BUDGET_EXCEEDED":
                raise
            # Only offer a precise override if the backend rejected the profile
            # default. A user-specified total always wins.
            total = exc.details.get("total")
            if not total or exc.details.get("hard_limit", True):
                return exc.message + ". Your cart is unchanged. Ask for a fresh preview or a cheaper dish."
            self.pending = {"stage": "BUDGET", "tool": tool, "args": args,
                            "total": total, "version": cart["version"]}
            return exc.message + f". Raise the budget to ₹{total} for this order only?"
        self.emit("cart_updated", **changed)
        if not changed["items"]:
            return "Your cart is empty."
        # Stream a verified result while the independent preview check runs.
        self.prefix = (self.intro or ("Cart update ho gaya." if self.hinglish else "Cart updated.")) + " "
        self.emit("text_delta", text=self.prefix)
        return await self.preview()

    async def run(self, message):
        text = clean(message)
        if text in YES:
            return await self.approve()
        if text in NO:
            return "I’ve stopped. No new action was taken."
        if HINGLISH.search(text):
            self.hinglish = message
            text = normalize_hinglish(text)
        if self.previous.get("stage") in {"OPTIONS", "ALTERNATIVE"}:
            choice = re.fullmatch(r"(?:the |option )?(first|second|third|1|2|3)(?: one)?", text)
            if choice:
                return await self.select(["first", "second", "third", "1", "2", "3"].index(choice[1]) % 3)
        if re.search(r"\b(?:do not|don't|never|stop)\s+(?:order|buy|add|place|cancel)", text):
            return "I haven’t changed your order."
        if re.fullmatch(r"(?:please )?(?:cancel|track)(?: my| the| last| my last)? order", text):
            if not self.order_id:
                return "I don’t have a recent order in this chat. Which order do you mean?"
            order = await self.call("track_order", order_id=self.order_id)
            self.emit("status_update", **order)
            if "cancel" in text and order["status"] in {"PLACED", "ACCEPTED"}:
                self.pending = {"stage": "CANCEL", "order": self.order_id}
                return f"Cancel order {self.order_id} for ₹{order['total']}?"
            return f"Order {self.order_id} is {order['status']}."
        if re.fullmatch(r"(?:clear|empty)(?: my| the)? cart", text):
            self.emit("cart_updated", **await self.call("clear_cart"))
            return "Cart and order limits cleared."
        cart = await self.call("view_cart")
        items = cart["items"]
        if re.fullmatch(r"(?:show |view )?(?:my )?cart", text):
            self.emit("cart_updated", **cart)
            return summary(cart) if items else "Your cart is empty."
        if re.fullmatch(r"(?:preview|checkout|check out)(?: my| the)?(?: order| cart)?", text):
            return await self.preview()
        intent = parse(text)
        earlier = self.previous.get("limits", {})
        if earlier:
            merged = {**earlier, **intent.limits}
            if not intent.swap:
                merged.pop("lower_spice", None)
            merged["allergens"] = sorted(set(earlier.get("allergens", []))
                                         | set(intent.limits.get("allergens", [])))
            intent.limits = merged
        if re.match(r"^(yes|confirm|haan)\b", text) and not (intent.edit or intent.swap):
            return "I haven’t placed anything. What would you like to change?"
        old = None
        if intent.edit or intent.swap:
            if len(items) != 1:
                return ("Which item should I change?" if items
                        else "Your cart is empty. Which dish would you like?")
            old = items[0]
            if intent.edit and not intent.swap:
                qty = intent.quantity
                if "remove" in text:
                    qty = 0
                if "double it" in text:
                    qty = old["quantity"] * 2
                if qty is None:
                    return "What quantity would you like?"
                return await self.mutate(cart, "update_cart_item", {
                    "dish_id": old["dish_id"], "quantity": qty, **intent.limits,
                })
            if "less spicy" in text:
                if not old["spice_level"]:
                    return "This dish is already at spice level zero. Which other dish would you like?"
                intent.limits["max_spice_level"] = old["spice_level"] - 1
                intent.limits["lower_spice"] = True
                intent.limits.pop("min_spice_level", None)
        if re.search(r"\b(my usual|my favou?rites|past orders|order again|meri pasand)\b", text):
            quantity = intent.quantity or 1
            choices = (await self.call("get_favourites", **intent.limits, quantity=quantity,
                                       expected_version=cart["version"]))["items"]
            if not choices:
                self.pending = {"stage": "LIMITS", "limits": intent.limits}
                return "No delivered favourites fit your current cart and limits. Which dish should I look for?"
            self.pending = {
                "stage": "OPTIONS", "limits": intent.limits, "version": cart["version"],
                "ids": [d["dish_id"] for d in choices], "old": None, "quantity": quantity,
            }
            self.emit("options", items=choices)
            names = " · ".join(f"{quantity} × {d['name']} ₹{quantity * d['price']}" for d in choices)
            return f"From your delivered orders, at current prices: {names}. Which would you like to add?"
        if not (intent.named or intent.limits or intent.swap or
                re.search(r"\b(breakfast|lunch|dinner|from)\b", text)):
            return "What kind of dish or cuisine would you like?"
        if not intent.named and not intent.limits.get("cuisine") and not intent.swap and not re.search(
            r"\b(spicy|mild|breakfast|lunch|dinner|from|meal|food|vegetarian|jain)\b", text
        ):
            self.pending = {"stage": "LIMITS", "limits": intent.limits}
            return "Which dish or cuisine should I look for with those restrictions?"
        chosen, choices, self.intro = await plan(
            self.tools, self.provider, self.messages, text, intent, cart, old, self.usage, self.hinglish,
        )
        if chosen is None:
            alternative = not choices
            qty = intent.quantity or (old["quantity"] if old else 1)
            if alternative and (intent.named or "from" in text):
                # Drop only the name query. Never relax safety, price or ETA.
                result = await self.call("search_restaurants", **intent.limits, limit=20)
                limits = cart["constraints"]
                budget = limits.get("budget_override") or (await self.call("get_profile"))["budget"]
                caps = [x for x in (limits.get("max_total"), intent.limits.get("max_total")) if x]
                choices = options(result, old, cart, related=intent.named, quantity=qty,
                                  budget=budget, cap=min(caps, default=None))[:1]
            if not choices:
                self.pending = {"stage": "LIMITS", "limits": intent.limits}
                return "I couldn’t find an eligible match. Which other dish should I check?"
            choices = choices[:3]
            self.pending = {
                "stage": "ALTERNATIVE" if alternative else "OPTIONS", "limits": intent.limits,
                "version": cart["version"], "ids": [d["dish_id"] for d in choices],
                "old": old["dish_id"] if old else None, "quantity": qty,
            }
            self.emit("options", items=choices)
            if alternative:
                item = choices[0]
                return (f"No exact match. Would you like {qty} × {item['name']} instead "
                        f"at ₹{item['price']} each, total ₹{qty * item['price']}, "
                        f"ETA {item['eta_minutes']} minutes?")
            return " · ".join(f"{d['name']} ₹{d['price']}" for d in choices) + ". Which would you like?"
        if old:
            return await self.mutate(cart, "replace_cart_item", {
                "old_dish_id": old["dish_id"], "new_dish_id": chosen["dish_id"],
                "quantity": intent.quantity or old["quantity"], **intent.limits,
            })
        return await self.mutate(cart, "add_to_cart", {
            "dish_id": chosen["dish_id"], "quantity": intent.quantity or 1, **intent.limits,
        })
