"""Independent follow-up checks using real local MCP, no cloud quota."""
import unittest
import test_remediation as support
from genie.authorization import decide
from genie.language import explicit
from genie.memory import Memory


class Holdout(unittest.TestCase):
    client = support.base.Chat.client
    setUp = support.base.Chat.setUp
    chat = support.base.Chat.chat
    call = support.base.Chat.call
    sql = support.base.Chat.sql
    assert_read = support.base.Chat.assert_read
    state = support.CommerceRegression.state
    cloud = support.CommerceRegression.cloud
    unchanged = support.CommerceRegression.unchanged

    @classmethod
    def setUpClass(cls):
        cls.server = support.LocalServer().start()
        cls.addClassCleanup(cls.server.__exit__)

    def test_existing_cart(self):
        self.call("add_to_cart", dish_id="D1216")
        before = self.state()
        self.unchanged(before, self.chat("Add dosa to my wishlist"))

    def test_direct_add_allowed(self):
        self.chat("Add dosa to my bag")
        self.assertEqual(self.state()[1:], (1, 1, 0))

    def test_mixed_known_batch(self):
        self.assertEqual(decide("add dosa and idli", Memory(), explicit("add dosa and idli")).operation, "add_multiple_items")


for slug, phrase in {
    "wishlist": "Add dosa to my wishlist",
    "favorites": "Add dosa to my favourites",
    "refund": "I want a refund for my dosa",
    "conditional": "Add dosa only once I confirm",
    "conditional_other": "Order dosa upon my approval",
    "choice_and_exclusion": "Add dosa or idli, no peanuts",
    "unknown_second": "Order one dosa and a mango lassi",
    "unknown_first": "Order a mango lassi and one dosa",
    "plus": "Add dosa + mango lassi",
    "unknown_side": "Order dosa with mango lassi",
}.items():
    setattr(Holdout, "test_" + slug, support.non_action(phrase))
