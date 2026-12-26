import unittest
from freshness import compare

class TestFreshness(unittest.TestCase):
    def setUp(self):
        self.config = {"map_revision":"m1","sources":[{"id":"adr","required":True}]}
        self.old = {"map_revision":"m1","sources":{"adr":{"ok":True,"revision":"1"}}}
    def test_unchanged(self):
        self.assertEqual(compare(self.config,self.old,self.old)["status"],"UNCHANGED")
    def test_changed(self):
        new = {"map_revision":"m1","sources":{"adr":{"ok":True,"revision":"2"}}}
        self.assertEqual(compare(self.config,self.old,new)["changed"],["adr"])
    def test_missing(self):
        self.assertEqual(compare(self.config,self.old,{"map_revision":"m1","sources":{}})["status"],"UNKNOWN")
    def test_failed(self):
        new = {"map_revision":"m1","sources":{"adr":{"ok":False,"revision":"1"}}}
        self.assertEqual(compare(self.config,self.old,new)["status"],"UNKNOWN")
    def test_map_changed(self):
        self.assertEqual(compare(self.config,self.old,dict(self.old,map_revision="m2"))["status"],"UNKNOWN")

if __name__ == "__main__":
    unittest.main()
