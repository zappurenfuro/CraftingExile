import copy
import json
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import sys
sys.path.insert(0,str(Path(__file__).resolve().parent))  # shared fixtures, also under 'python -m unittest tests.test_monitor'

from craftingexile.monitor_feed import Publisher, project, connection, publish_status, open_shared_text


def fixture():
    return dict(workflow_config=dict(sell=True,reprice=True,account='PRIVATE_ACCOUNT',policies={'p':{'enabled':True}}),
                catalog={'products':[{'id':'p','name':'Example product'}]},
                transfer_session={'recipe':'My preserved recipe','raw':'PRIVATE_ITEM','setup':{'image':'PRIVATE_IMAGE'}},
                workflow=dict(status='paused',reason='Price mismatch',phase='idle',job={'kind':'reprice'},
                    crafts=3,counts={'chaos':2},attempts={'chaos':3},events=[{'time':'2026-11-28T14:00:00+00:00','message':'Paused','token':'PRIVATE_TOKEN'}],
                    listings=[dict(id='l',product_id='p',name='Item',cell=[1,2],price={'amount':'388','currency':'chaos'},
                        status='listed',changed=100,check_result='Verified',raw='PRIVATE_ITEM')],
                    sales=[dict(product_name='Example product',time='2026-11-28T14:00:00+00:00',price={'amount':v,'currency':c})
                           for v,c in [('0.1','divine'),('0.2','divine'),('388','chaos')]]))


class MonitorTests(unittest.TestCase):
    def test_feed_can_be_replaced_while_viewer_holds_old_snapshot(self):
        with tempfile.TemporaryDirectory() as folder:
            path=Path(folder)/'status.json'; publisher=Publisher(path)
            publisher.publish({'version':1})
            with open_shared_text(path) as reader:
                publisher.publish({'version':2})
                self.assertEqual(json.load(reader),{'version':1})
            self.assertEqual(json.loads(path.read_text(encoding='utf-8')),{'version':2})

    def test_projection_preserves_source_and_excludes_private_fields(self):
        state=fixture(); before=copy.deepcopy(state); result=project(state)
        self.assertEqual(state,before)
        self.assertNotIn('PRIVATE_',json.dumps(result))
        self.assertEqual(result['listings'][0]['price'],'388 chaos')
        self.assertEqual(result['recipe'],'My preserved recipe')
        self.assertEqual(result['recorded_sales'],{'divine':'0.3','chaos':'388'})

    def test_storage_summary_is_counts_only_and_cached(self):
        from test_workflow import state
        from craftingexile import monitor_feed
        value=state(); before=copy.deepcopy(value)
        first=monitor_feed.storage_view(value)
        self.assertEqual(value,before)
        text=json.dumps(first)
        self.assertNotIn('Item Class',text); self.assertNotIn('Rarity',text)
        self.assertEqual({'checked','products','other','free','bases','base_free','recipes'},set(first))
        self.assertEqual(len(first['products']),len(value['catalog']['products']))
        self.assertEqual(first['free']+first['other']+sum(p['stored'] for p in first['products']),
                         len(value['snapshots']['4']['records']))
        with unittest.mock.patch('craftingexile.inventory_catalog.stock_report') as report:
            self.assertEqual(monitor_feed.storage_view(value),first)  # unchanged scans: no reclassification
            report.assert_not_called()
        value['snapshots']['4']['finished']='2026-11-30T12:00:00+00:00'
        with unittest.mock.patch('craftingexile.inventory_catalog.stock_report',side_effect=KeyError('x')):
            self.assertIsNone(monitor_feed.storage_view(value))  # a summary failure never breaks the feed
        self.assertIn('storage',project(fixture()))

    def test_ledger_has_every_sale_and_names_early_sales_by_product(self):
        from craftingexile import monitor_feed
        state=fixture()
        state['workflow']['sales'].insert(0,dict(id='old',product_id='p',name='Armageddon Glimmer',
            time='2026-11-28T05:43:55+00:00',price={'amount':'90','currency':'chaos'}))  # pre-1.0.15: no product_name
        for i in range(250):
            state['workflow']['sales'].append(dict(id=str(i),product_id='p',product_name='Example product',
                time=f'2026-11-29T{i//60:02d}:{i%60:02d}:00+00:00',price={'amount':'1','currency':'chaos'}))
        result=project(state)
        self.assertEqual(len(result['sales']),200)
        ledger=result['sales_ledger']
        self.assertEqual(len(ledger['rows']),254)
        self.assertEqual(ledger['products'],['Example product'])  # never the item's own name
        self.assertEqual(ledger['rows'][0],[1795844635,0,'90','chaos'])
        self.assertEqual(result['sales'][0]['product'],'Example product')
        self.assertIs(monitor_feed.sales_ledger(state),ledger)  # cached until a sale is added
        self.assertNotIn('PRIVATE_',json.dumps(ledger))

    def test_bounded_activity(self):
        state=fixture(); state['workflow']['events']*=500
        self.assertEqual(len(project(state)['events']),200)

    def test_publisher_uses_snapshot_and_never_opens_journal(self):
        with tempfile.TemporaryDirectory() as folder:
            from unittest.mock import patch
            root=Path(folder); source=root/'duo'/'workflow-data'/'inventory.json'; source.parent.mkdir(parents=True)
            raw=json.dumps(fixture()).encode('utf-8'); source.write_bytes(raw)
            publisher=Publisher(root/'shared'/'status.json')
            snapshot=project(fixture())
            with patch('pathlib.Path.read_text',side_effect=AssertionError('No journal reads allowed')):
                self.assertTrue(publish_status(publisher,snapshot,100,'test build'))
            self.assertEqual(source.read_bytes(),raw)
            self.assertEqual(json.loads(publisher.output.read_text(encoding='utf-8'))['workflow'],snapshot)
            self.assertFalse(list(publisher.output.parent.glob('*.tmp')))

    def test_feed_failure_never_propagates_to_workflow(self):
        from unittest.mock import Mock
        publisher=Mock(); publisher.publish.side_effect=PermissionError('locked')
        self.assertFalse(publish_status(publisher,project(fixture()),100,'test build'))

    def test_snapshot_is_detached_from_later_worker_changes(self):
        state=fixture(); result=project(state)
        state['workflow']['counts']['chaos']=999
        state['workflow']['events'][0]['message']='Changed'
        state['workflow']['listings'][0]['cell'][0]=9
        self.assertEqual(result['counts']['chaos'],2)
        self.assertEqual(result['events'][0]['message'],'Paused')
        self.assertEqual(result['listings'][0]['cell'],[1,2])

    def test_stale_closed_and_error_never_show_live(self):
        good={'published_at':100,'workflow_running':True,'error':''}
        self.assertTrue(connection(good,102)[1])
        for change,now in [({},109),({'workflow_running':False},101),({'workflow_running':None},101),
                           ({'error':'unreadable'},101),({'published_at':float('nan')},101),({},90)]:
            self.assertFalse(connection(dict(good,**change),now)[1])
        self.assertFalse(connection(None,100)[1])

    def test_viewer_reads_only_and_marks_feed_loss(self):
        from PySide6.QtWidgets import QApplication, QAbstractItemView
        from craftingexile.monitor_app import MonitorWindow
        import time
        app=QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            feed=Path(folder)/'status.json'
            payload=dict(schema=1,published_at=time.time(),workflow_running=True,workflow=project(fixture()),error='')
            raw=json.dumps(payload).encode('utf-8'); feed.write_bytes(raw)
            window=MonitorWindow(feed); window.timer.stop()
            self.assertEqual(window.status.text(),'Paused')
            self.assertEqual(window.listings.item(0,1).text(),'388 c')
            self.assertEqual(window.grid.height(),3*16+2*4)  # three shop rows; the list gets the room
            self.assertIn('1.0.31',window.stock.item(0,0).text())  # older feeds have no storage yet
            payload['workflow']['storage']=dict(checked='2026-11-30T11:38:26+00:00',other=1,free=140,bases=3,base_free=141,
                products=[dict(name='Example product',stored=2,target=1,listing_target=3)],
                recipes=[dict(name='My preserved recipe',bases=3,enabled=True),dict(name='Off',bases=0,enabled=False)])
            Publisher(feed).publish(payload); window.refresh()
            self.assertEqual([window.stock.item(0,c).text() for c in range(3)],['Example product','2 / 1','1 / 3'])
            self.assertEqual(window.bases.rowCount(),1)
            self.assertEqual(window.bases.item(0,1).text(),'3')
            self.assertIn('1 other',window.stock_meta.text())
            payload['workflow']['sales_ledger']=dict(products=['Old product','Example product'],
                rows=[[1796017435,0,'500','chaos']]+[[1796100000+i,1,'1','chaos'] for i in range(300)])
            Publisher(feed).publish(payload); window.refresh()
            self.assertEqual(window.sales.rowCount(),200)  # recent list stays the newest 200
            self.assertEqual(window.products.entries[0]['product'],'Old product')  # all time, not the last 200
            self.assertEqual(window.products.entries[1]['count'],300)
            self.assertTrue(window.products_meta.text().startswith('since '))
            raw=feed.read_bytes()
            self.assertEqual(window.listings.editTriggers(),QAbstractItemView.NoEditTriggers)
            self.assertEqual(feed.read_bytes(),raw)
            payload['workflow']['crafts']=4
            payload['workflow']['counts']['chaos']=9
            Publisher(feed).publish(payload); window.refresh()
            self.assertEqual(window.metrics[0].text(),'4')
            self.assertEqual(window.metrics[3].text(),'9')
            feed.unlink(); window.refresh()
            self.assertIn('unavailable',window.connection_label.text())
            self.assertIn('Last known',window.status.text())
            self.assertEqual(window.listings.item(0,3).text(),'Feed unavailable')
            window.close()

    def test_recipe_stats_projection_and_monitor_table(self):
        from PySide6.QtWidgets import QApplication
        from craftingexile.monitor_app import MonitorWindow
        from craftingexile.workflow_engine import WorkflowEngine
        import threading, time

        state = fixture()
        state['catalog']['recipes'] = [{'id': 'rec-1', 'name': 'Crit Cluster'}]
        engine = WorkflowEngine(state, live=None, market=None, persist=lambda s: None,
                                stop=threading.Event(), emit=lambda m: None)
        job1 = dict(kind='craft', craft_counts={'alteration': 120, 'augmentation': 30, 'regal': 6, 'scouring': 5, 'exalted': 3},
                    craft_attempts={'alteration': 120, 'augmentation': 30, 'regal': 6, 'scouring': 5, 'exalted': 3},
                    craft_seconds=90.0)
        session1 = dict(recipe='Crit Cluster', assignment={'id': 'rec-1', 'name': 'Crit Cluster'},
                        craft={'product': {'name': 'Pressure Points + Quick Getaway'}})
        engine._count_craft(job1, session1)

        job2 = dict(kind='craft', craft_counts={'alteration': 80, 'augmentation': 20, 'regal': 4, 'scouring': 3, 'exalted': 1},
                    craft_attempts={'alteration': 80, 'augmentation': 20, 'regal': 4, 'scouring': 3, 'exalted': 1},
                    craft_seconds=150.0)
        session2 = dict(recipe='Crit Cluster', assignment={'id': 'rec-1', 'name': 'Crit Cluster'},
                        craft={'product': {'name': 'Pressure Points + Overwhelming Malice'}})
        engine._count_craft(job2, session2)

        projected = project(state)
        self.assertEqual(len(projected['recipe_stats']), 1)
        rs = projected['recipe_stats'][0]
        self.assertEqual(rs['name'], 'Crit Cluster')
        self.assertEqual(rs['crafts'], 2)
        self.assertEqual(rs['seconds'], 240.0)
        self.assertEqual(rs['counts']['alteration'], 200)
        self.assertEqual(rs['counts']['exalted'], 4)
        self.assertEqual(rs['products']['Pressure Points + Quick Getaway'], 1)
        self.assertEqual(rs['products']['Pressure Points + Overwhelming Malice'], 1)

        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            feed = Path(folder) / 'status.json'
            payload = dict(schema=1, published_at=time.time(), workflow_running=True, workflow=projected, error='')
            Publisher(feed).publish(payload)
            window = MonitorWindow(feed); window.timer.stop()
            self.assertEqual(window.recipe_costs.rowCount(), 1)
            row = [window.recipe_costs.item(0, c).text() for c in range(9)]
            self.assertEqual(row, ['Crit Cluster', '2', '2.0m', '100.0', '25.0', '5.0', '4.0', '2.0', '136.0'])
            tip = window.recipe_costs.item(0, 0).toolTip()
            self.assertIn('Alteration: 200', tip)
            self.assertIn('Pressure Points + Overwhelming Malice (1x)', tip)
            window.close()


if __name__=='__main__': unittest.main()
