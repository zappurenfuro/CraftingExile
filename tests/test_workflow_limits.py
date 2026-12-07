import copy
import threading
import unittest
from unittest.mock import Mock
from test_workflow import state as base_state
from craftingexile.inventory_craft import default_config

def state():
    s=base_state();s["craft_config"]=default_config()
    for entry in s["craft_config"]["currencies"].values(): entry["positions"]=[[10,20]]
    return s
from craftingexile.workflow_limits import update_limits, sync_currency_limits
from craftingexile.workflow_engine import WorkflowEngine


class LimitTests(unittest.TestCase):
    def test_unlimited_total_continues_past_prior_spend_but_finite_currency_still_exhausts(self):
        s=state(); s['craft_config']['total_limit']=0; s['workflow_config']['max_currency']=0
        s['workflow']['attempts']={'alteration':500000,'regal':5}
        s['craft_config']['currencies']['alteration']['limit']=0
        s['craft_config']['currencies']['regal']['limit']=5
        config=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock()).remaining()
        self.assertEqual(config['total_limit'],0)
        self.assertTrue(config['currencies']['alteration']['unlimited'])
        self.assertEqual(config['currencies']['regal']['limit'],0)
        self.assertFalse(config['currencies']['regal']['unlimited'])

    def test_finite_total_still_applies_when_other_total_is_zero(self):
        for first,second in ((0,10),(10,0)):
            s=state(); s['craft_config']['total_limit']=first; s['workflow_config']['max_currency']=second
            s['workflow']['attempts']={'alteration':10}
            with self.assertRaisesRegex(RuntimeError,'currency limit reached'):
                WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock()).remaining()

    def test_zero_total_can_be_saved_without_resetting_session(self):
        s=state(); before=copy.deepcopy(s)
        update_limits(s,{k:v['limit'] for k,v in s['craft_config']['currencies'].items()},0,20)
        self.assertEqual(s['craft_config']['total_limit'],0)
        self.assertEqual(s['workflow_config']['max_currency'],0)
        for key in ('attempts','counts','crafts','job'):
            self.assertEqual(s['workflow'][key],before['workflow'][key])

    def test_unlimited_worker_can_craft_and_still_stop_on_request(self):
        from test_inventory_craft import craft_state, Factory, NORMAL, MAGIC, PRODUCT
        from craftingexile.inventory_craft import craft_one
        from craftingexile.workflow import initialize
        for cancel in (False,True):
            s=craft_state();initialize(s); s['craft_config']['total_limit']=0; s['workflow_config']['max_currency']=0
            for entry in s['craft_config']['currencies'].values(): entry['limit']=0
            s['workflow']['attempts']={'transmutation':200000}
            config=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock()).remaining()
            stop=threading.Event(); factory=Factory([NORMAL,MAGIC,PRODUCT])
            def emit(event):
                if cancel and event['type']=='count': stop.set()
            result=craft_one(s,stop,Mock(),emit,factory,lambda *args:None,config_override=config)
            self.assertEqual(result['status'],'stopped' if cancel else 'success')
            self.assertEqual(len(factory.backend.actions),1 if cancel else 2)

    def test_paused_budget_increase_keeps_item_and_spend(self):
        s=state();s['workflow'].update(status='paused',job={'kind':'craft'},attempts={'alteration':1000})
        before=copy.deepcopy(s)
        limits={k:v['limit'] for k,v in s['craft_config']['currencies'].items()}
        limits['alteration']=5000
        update_limits(s,limits,10000,20)
        e=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock())
        self.assertEqual(e.remaining()['currencies']['alteration']['limit'],4000)
        self.assertEqual(s['workflow']['job'],before['workflow']['job'])
        self.assertEqual(s['workflow']['attempts'],before['workflow']['attempts'])
        for key in ('transfer_session','merchant_listing','catalog'):
            self.assertEqual(s.get(key),before.get(key))
        self.assertEqual(s['workflow']['listings'],before['workflow']['listings'])

    def test_running_edit_is_rejected_without_mutation(self):
        s=state();s['workflow']['status']='waiting';before=copy.deepcopy(s)
        with self.assertRaisesRegex(ValueError,'Pause'):update_limits(s,{},10000,20)
        self.assertEqual(s,before)

    def test_invalid_budget_is_rejected_without_partial_edit(self):
        s=state();before=copy.deepcopy(s)
        limits={k:v['limit'] for k,v in s['craft_config']['currencies'].items()}
        limits['alteration']=-1
        with self.assertRaises(ValueError):update_limits(s,limits,10000,20)
        self.assertEqual(s,before)

    def test_zero_is_unlimited_within_remaining_total_budget(self):
        s=state();s['workflow']['attempts']={'alteration':1000,'regal':10}
        s['craft_config']['total_limit']=10000
        s['craft_config']['currencies']['alteration']['limit']=0
        e=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock())
        self.assertEqual(e.remaining()['currencies']['alteration']['limit'],8990)
        self.assertEqual(s['craft_config']['currencies']['alteration']['limit'],0)

    def test_exhausted_finite_budget_does_not_become_unlimited(self):
        s=state();s['workflow']['attempts']={'alteration':1000}
        s['craft_config']['total_limit']=10000
        s['craft_config']['currencies']['alteration']['limit']=1000
        e=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock())
        self.assertEqual(e.remaining()['currencies']['alteration']['limit'],0)

    def test_zero_without_position_cannot_enable_currency_input(self):
        s=state();s['craft_config']['currencies']['alteration'].update(limit=0,positions=[])
        e=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock())
        self.assertEqual(e.remaining()['currencies']['alteration']['limit'],0)

    def test_normal_unlimited_overrides_old_workflow_ceiling_without_resetting_spend(self):
        s=state();s['workflow']['attempts']={'alteration':1000}
        s['craft_config']['total_limit']=10000
        s['craft_config']['currencies']['alteration']['limit']=1000
        before=copy.deepcopy(s)
        self.assertTrue(sync_currency_limits(s,{'alteration':{'limit':0}}))
        self.assertEqual(WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock()).remaining()['currencies']['alteration']['limit'],9000)
        self.assertEqual(s['workflow']['attempts'],before['workflow']['attempts'])
        self.assertEqual(s['craft_config']['currencies']['alteration']['positions'],before['craft_config']['currencies']['alteration']['positions'])
        self.assertFalse(sync_currency_limits(s,{'alteration':{'limit':0}}))

    def test_repaired_unlimited_budget_reaches_currency_worker_after_old_limit(self):
        from test_inventory_craft import craft_state, Factory, MAGIC, PRODUCT, notable
        from test_inventory import cluster
        from craftingexile.inventory_craft import craft_one
        from craftingexile.workflow import initialize
        s=craft_state();initialize(s)
        s['craft_config']['total_limit']=10000
        s['workflow']['attempts']={'alteration':1000}
        s['craft_config']['currencies']['alteration']['limit']=1000
        sync_currency_limits(s,{'alteration':{'limit':0}})
        bad=cluster(rarity='Magic',extra=notable('Renewal'))
        s['transfer_session']['assignment']['recipe']['use_augment']=False
        factory=Factory([bad,MAGIC,PRODUCT])
        config=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock()).remaining()
        result=craft_one(s,threading.Event(),Mock(),backend_factory=factory,preflight=lambda *a:None,config_override=config)
        self.assertEqual(result['status'],'success')
        self.assertIn('alteration',[a[0] for a in factory.backend.actions])

    def test_completed_item_advances_refill_turn_only_once(self):
        from test_inventory_craft import craft_state
        from craftingexile.workflow import initialize
        s=craft_state();initialize(s)
        s['transfer_session']['phase']='complete'
        recipe_id=s['transfer_session']['assignment']['id']
        s['workflow']['job']={'kind':'craft'}
        engine=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock())
        engine.run_job();engine.run_job()
        self.assertEqual(s['workflow']['refill_served'][recipe_id],1)
        self.assertEqual(s['workflow']['crafts'],1)

class CraftLimitZeroTests(unittest.TestCase):
    """A craft limit of 0 means unlimited crafts; currency limits still apply."""
    def test_zero_craft_limit_is_valid_and_out_of_range_is_not(self):
        from craftingexile.workflow import settings_issues
        s=state(); s['workflow_config'].update(sell=False)
        for value,ok in ((0,True),(1,True),(1000,True),(-1,False),(1001,False),(2.5,False)):
            s['workflow_config']['max_crafts']=value
            issues=[i for i in settings_issues(s) if 'Craft limit' in i]
            self.assertEqual(not issues,ok,value)
        self.assertIn('0 means unlimited',issues[0])

    def test_zero_craft_limit_can_be_saved(self):
        s=state(); limits={k:v['limit'] for k,v in s['craft_config']['currencies'].items()}
        update_limits(s,limits,10000,0)
        self.assertEqual(s['workflow_config']['max_crafts'],0)
        with self.assertRaisesRegex(ValueError,'0 means unlimited'):update_limits(s,limits,10000,-1)

    def start_craft(self,max_crafts,crafts):
        from unittest.mock import patch
        from test_workflow import snapshot
        s=state(); s['workflow_config'].update(sell=False,max_crafts=max_crafts); s['workflow']['crafts']=crafts
        e=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock())
        e.scan=Mock(return_value=snapshot()); e.run_job=Mock(); e.remaining=Mock()
        plan={'stock':[{'shortfall':1}],'unassigned':[],'jobs':[{'status':'Preview available','recipe':'r','recipe_id':'r','issues':[]}]}
        with patch('craftingexile.workflow_engine.make_plan',return_value=plan),                 patch('craftingexile.workflow_engine.new_session',return_value={'phase':'ready'}),                 patch('craftingexile.workflow_engine.pin_assignment'):
            return e.cycle(),s,e

    def test_zero_craft_limit_keeps_starting_crafts(self):
        busy,s,e=self.start_craft(0,5000)
        self.assertTrue(busy)
        self.assertEqual(s['workflow']['job'],{'kind':'craft'})
        e.run_job.assert_called_once()

    def test_finite_craft_limit_still_stops(self):
        with self.assertRaisesRegex(RuntimeError,'Craft limit reached'):self.start_craft(20,20)
        busy,s,e=self.start_craft(20,19)
        self.assertTrue(busy)
