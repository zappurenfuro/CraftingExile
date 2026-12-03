import copy
import threading
import unittest
from unittest.mock import Mock

from test_inventory_craft import craft_state, Factory, MAGIC, PRODUCT, notable
from test_inventory import cluster
from test_inventory_transfer import World
from craftingexile.inventory_craft import craft_one
from craftingexile.inventory_transfer import run_leg
from craftingexile.workflow import initialize, record_listing, reconcile
from craftingexile.workflow_engine import WorkflowEngine
from craftingexile.workflow_sales import sales_view
from craftingexile.workflow_schedule import checked
from craftingexile.workflow_market import product_query
from test_workflow import state, snapshot


class PriorityTests(unittest.TestCase):
    def test_due_check_yields_after_verified_action_and_releases_selection(self):
        s=craft_state();s['transfer_session']['assignment']['recipe']['use_augment']=False
        bad=cluster(rarity='Magic',extra=notable('Renewal'))
        factory=Factory([bad,MAGIC,PRODUCT])
        result=craft_one(s,threading.Event(),Mock(),backend_factory=factory,preflight=lambda *a:None,
                         yield_check=lambda:len(factory.backend.actions)>=1)
        self.assertEqual(result['status'],'yielded')
        self.assertEqual([a[0] for a in factory.backend.actions],['alteration'])
        self.assertTrue(factory.backend.released)
        self.assertEqual(s['transfer_session']['phase'],'price_pause')
        self.assertEqual(s['transfer_session']['raw'],MAGIC)
        self.assertIsNone(s['transfer_session']['craft']['pending'])

    def test_park_and_unpark_keep_recipe_and_destination(self):
        s=craft_state();session=s['transfer_session'];session['phase']='price_pause'
        world=World(s);world.items={(1000,500):world.raw}
        destination=copy.deepcopy(session['destination']);assignment=copy.deepcopy(session['assignment'])
        run_leg(s,'park',world,world,Mock())
        self.assertEqual(session['phase'],'parked');self.assertIsNone(world.held)
        self.assertEqual(world.items,{(100,100):world.raw})
        run_leg(s,'unpark',world,world,Mock())
        self.assertEqual(session['phase'],'staged');self.assertIsNone(world.held)
        self.assertEqual(world.items,{(1000,500):world.raw})
        self.assertEqual(session['destination'],destination);self.assertEqual(session['assignment'],assignment)

    def test_price_failure_preserves_parked_craft_for_resume(self):
        s=craft_state();initialize(s);s['transfer_session']['phase']='price_pause'
        job={'kind':'craft'};s['workflow']['job']=job
        live=Mock();live.transfer.side_effect=lambda *a:s['transfer_session'].update(phase='parked')
        e=WorkflowEngine(s,threading.Event(),Mock(),live,Mock())
        e.park_craft(job)
        self.assertIsNone(s['workflow']['job']);self.assertEqual(s['workflow']['suspended_craft'],job)
        e.monitor_prices=Mock(side_effect=RuntimeError('Price unavailable'))
        with self.assertRaises(RuntimeError):e.resume_suspended()
        self.assertEqual(s['transfer_session']['phase'],'parked')
        self.assertEqual(s['workflow']['suspended_craft'],job)
        e.monitor_prices=Mock();e.resume_suspended()
        self.assertEqual(s['workflow']['job'],job);self.assertNotIn('suspended_craft',s['workflow'])

    def test_due_price_is_handled_before_unparking(self):
        s=state();row=record_listing(s,s['merchant_listing'],0)
        s['transfer_session']={'phase':'parked'};s['workflow']['job']={'kind':'craft'}
        live=Mock();e=WorkflowEngine(s,threading.Event(),Mock(),live,Mock(),clock=lambda:1000)
        e.run_job()
        live.transfer.assert_not_called();live.craft.assert_not_called()
        self.assertEqual(s['workflow']['suspended_craft'],{'kind':'craft'})

    def test_stop_during_handoff_never_restores_craft_automatically(self):
        s=craft_state();initialize(s);s['workflow']['suspended_craft']={'kind':'craft'}
        e=WorkflowEngine(s,threading.Event(),Mock(),Mock(),Mock())
        e.monitor_prices=Mock(side_effect=e.stop.set)
        with self.assertRaises(RuntimeError):e.resume_suspended()
        self.assertIn('suspended_craft',s['workflow']);self.assertIsNone(s['workflow']['job'])

    def test_complete_handoff_resumes_same_item_without_double_counting(self):
        s=craft_state();initialize(s);s['workflow']['job']={'kind':'craft'}
        s['transfer_session']['assignment']['recipe']['use_augment']=False
        s['workflow']['listings']=[{'id':'listing','product_id':'life','name':'Listed jewel','status':'listed','changed':0}]
        current=[899];events=[];calls=[0];live=Mock()
        bad=cluster(rarity='Magic',extra=notable('Renewal'))
        def craft(config,persist,emit,yield_check=None):
            events.append('craft');calls[0]+=1
            factory=Factory([bad,MAGIC,PRODUCT] if calls[0]==1 else [MAGIC,PRODUCT])
            def backend(*args):
                value=factory(*args);apply=value.apply_currency
                def advance(*a,**kw):
                    result=apply(*a,**kw);current[0]=1000;return result
                value.apply_currency=advance;return value
            return craft_one(s,threading.Event(),persist,emit,backend,lambda *a:None,config,yield_check)
        def transfer(leg,persist):
            events.append(leg)
            s['transfer_session']['phase']={'park':'parked','unpark':'staged',2:'complete'}[leg]
            persist(s)
        live.craft.side_effect=craft;live.transfer.side_effect=transfer
        e=WorkflowEngine(s,threading.Event(),Mock(),live,Mock(),clock=lambda:current[0])
        e._run_job()
        self.assertEqual(s['workflow']['attempts'],{'alteration':1})
        def price_check():
            events.append('price');checked(s['workflow']['listings'][0],1000,'Kept price')
        e.monitor_prices=price_check;e.resume_suspended();e._run_job()
        self.assertEqual(events,['craft','park','price','unpark','craft',2])
        self.assertEqual(s['workflow']['attempts'],{'alteration':1,'regal':1})
        self.assertEqual(s['workflow']['crafts'],1);self.assertIsNone(s['workflow']['job'])

    def test_physical_stop_takes_precedence_over_scheduled_yield(self):
        s=craft_state();factory=Factory([cluster(rarity='Magic',extra=notable('Renewal')),MAGIC,PRODUCT])
        stop=threading.Event()
        def due():stop.set();return True
        result=craft_one(s,stop,Mock(),backend_factory=factory,preflight=lambda *a:None,yield_check=due)
        self.assertEqual(result['status'],'stopped')
        self.assertEqual(s['transfer_session']['phase'],'craft_stopped')
        self.assertFalse(factory.backend.actions)


class SalesTests(unittest.TestCase):
    def test_latest_price_and_independent_totals_persist_after_new_scan(self):
        s=state();session=s['merchant_listing']
        from craftingexile.merchant_listing import price_spec
        session['price']=price_spec('108','chaos');row=record_listing(s,session,10)
        session['price']=price_spec('107','chaos');record_listing(s,session,20)
        reconcile(s,snapshot(),30);reconcile(s,snapshot(),40)
        self.assertEqual(len(s['workflow']['sales']),1)
        session['price']=price_spec('2.5','divine');record_listing(s,session,50)
        reconcile(s,snapshot(),60)
        view=sales_view(s)
        self.assertEqual(view['totals'],{'chaos':'107','divine':'2.5'})
        self.assertEqual(len(view['rows']),2)
        self.assertEqual(view['rows'][0]['price'],'2.5 divine')

    def test_duplicate_or_partial_scan_never_records_sale(self):
        s=state();record_listing(s,s['merchant_listing'],10)
        scan=snapshot();scan['records'][-1]=copy.deepcopy(scan['records'][0])
        with self.assertRaises(RuntimeError):reconcile(s,scan,30)
        self.assertEqual(s['workflow']['sales'],[])

    def test_identical_neighbour_is_not_mistaken_for_sold_item(self):
        from craftingexile.merchant_listing import price_spec
        s=state();session=s['merchant_listing']
        session['price']=price_spec('100','chaos');first=record_listing(s,session,10)
        session['destination']['column']=2;session['price']=price_spec('120','chaos')
        second=record_listing(s,session,20)
        scan=snapshot(session['raw']+'\n--------\nNote: ~b/o 120 chaos')
        scan['records'][1].update(raw=scan['records'][0]['raw'],item=scan['records'][0]['item'],status='Read')
        scan['records'][0].update(raw='',item=None,status='Empty')
        reconcile(s,scan,30)
        self.assertEqual(first['status'],'sold');self.assertEqual(second['status'],'listed')
        self.assertEqual(s['workflow']['sales'][0]['price']['amount'],'100')


class PriceRangeTests(unittest.TestCase):
    def test_both_four_and_five_search_four_to_five_with_level_one(self):
        s=state();product=s['catalog']['products'][0]
        entries=[{'id':'explicit.'+str(i),'text':'1 Added Passive Skill is '+name,'type':'explicit'} for i,name in enumerate(product['notables'])]
        entries += [{'id':'enchant.family','text':'Added Small Passive Skills grant: '+product['filters']['family'],'type':'enchant'},
                    {'id':'enchant.passives','text':'Adds # Passive Skills','type':'enchant'}]
        for count in (4,5):
            raw=cluster(rarity='Rare').replace('Adds 5 Passive Skills','Adds '+str(count)+' Passive Skills')
            saved={'query':{'stats':[{'type':'and','filters':[{'id':'enchant.passives','value':{'min':5,'max':5}}]}],
                            'filters':{'misc_filters':{'filters':{'ilvl':{'min':84,'max':84}}}}}}
            query=product_query(product,{'currency':'chaos','price_ilvl_min':84},entries,raw,saved)['query']
            passive=[f for g in query['stats'] for f in g['filters'] if f['id']=='enchant.passives']
            self.assertEqual(passive,[{'id':'enchant.passives','disabled':False,'value':{'min':4,'max':5}}])
            self.assertEqual(query['filters']['misc_filters']['filters']['ilvl'],{'min':1})
