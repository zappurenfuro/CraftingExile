import copy
import unittest
from craftingexile.workflow_positions import migrate_positions, sync_positions, SYNC_KEY
from craftingexile.storage import default_state
from test_workflow_limits import state

class PositionSyncTests(unittest.TestCase):
    def test_workflow_wins_first_time_without_changing_other_data(self):
        inventory=state(); user=default_state(); before=copy.deepcopy(inventory); olduser=copy.deepcopy(user)
        inventory['craft_config']['currencies']['chaos']['positions']=[[-50,300],[80,400]]
        before=copy.deepcopy(inventory)
        self.assertTrue(migrate_positions(inventory,user))
        for key,entry in inventory['craft_config']['currencies'].items():
            self.assertEqual(user['currencies'][key]['positions'],entry['positions'])
            olduser['currencies'][key]['positions']=entry['positions']
        self.assertEqual(user,olduser)
        before[SYNC_KEY]=1; self.assertEqual(inventory,before)
        user['currencies']['chaos']['positions']=[[123,456]]
        self.assertFalse(migrate_positions(inventory,user))
        self.assertEqual(user['currencies']['chaos']['positions'],[[123,456]])

    def test_edits_additions_and_removal_sync_without_aliasing_or_other_changes(self):
        inventory=state(); user=default_state(); migrate_positions(inventory,user)
        before=copy.deepcopy(inventory)
        for points in ([[1,2],[3,4]],[[7,8]],[]):
            user['currencies']['chaos']['positions']=copy.deepcopy(points)
            self.assertTrue(sync_positions(inventory,user['currencies']))
            self.assertEqual(inventory['craft_config']['currencies']['chaos']['positions'],points)
            self.assertFalse(sync_positions(inventory,user['currencies']))
        for key in ('catalog','transfer_session','merchant_listing','workflow_config'):
            self.assertEqual(inventory.get(key),before.get(key))
        for key in ('attempts','counts','crafts','job','listings'):
            self.assertEqual(inventory['workflow'][key],before['workflow'][key])
        self.assertEqual(inventory['craft_config']['total_limit'],before['craft_config']['total_limit'])

    def test_invalid_and_active_edits_do_not_partially_mutate(self):
        inventory=state(); user=default_state(); migrate_positions(inventory,user)
        user['currencies']['transmutation']['positions']=[[999,888]]
        user['currencies']['chaos']['positions']=[[1,'bad']]
        before=copy.deepcopy(inventory)
        with self.assertRaises(ValueError): sync_positions(inventory,user['currencies'])
        self.assertEqual(inventory,before)
        inventory['workflow']['status']='running'; before=copy.deepcopy(inventory)
        with self.assertRaisesRegex(ValueError,'Pause'): sync_positions(inventory,user['currencies'])
        self.assertEqual(inventory,before)
