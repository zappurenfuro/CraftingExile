import copy
import os
from datetime import datetime, timezone, timedelta
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from craftingexile.inventory import identify
from craftingexile.inventory_plan import make_plan
from test_inventory import cluster
from test_inventory_catalog import catalog_with_recipe, LIFE_EXAMPLE

AT = datetime(2026, 11, 28, 0, 0, tzinfo=timezone.utc)


def state_for_plan(base_count=2):
    catalog = catalog_with_recipe()
    catalog["products"][0]["storage_target"] = 1
    grid = dict(first=[100, 100], last=[650, 650])
    state = dict(grid=grid, catalog=catalog, snapshots={}, empty_reference=dict(accepted=True, verified=True, id="test-reference", grid=grid))
    for tab in ("3", "4"):
        records = []
        for row in range(1, 13):
            for col in range(1, 13):
                record = dict(row=row, column=col, x=100+(col-1)*50, y=100+(row-1)*50,
                              checked=AT.isoformat(), raw="", item=None, status="Empty", reason="test empty",
                              visual=dict(empty_candidate=True))
                if tab == "3" and row == 1 and col <= base_count:
                    record.update(raw=cluster(rarity="Normal"), status="Read", visual=dict(empty_candidate=False))
                    record["item"] = identify(record["raw"], tab)
                records.append(record)
        state["snapshots"][tab] = dict(tab=tab, grid=grid, started=AT.isoformat(), finished=AT.isoformat(),
                                      state="Scan finished", scan_mode="fast", reference_id="test-reference", records=records)
    return state


class PlannerTests(unittest.TestCase):
    def test_proposes_one_attempt_with_distinct_source_and_storage(self):
        state = state_for_plan()
        before = copy.deepcopy(state)
        plan = make_plan(state, AT)
        self.assertTrue(plan["read_only"])
        job = plan["jobs"][0]
        self.assertEqual(job["status"], "Preview available")
        self.assertEqual(job["source"]["tab"], "3")
        self.assertEqual(job["destination"]["tab"], "4")
        self.assertEqual(job["first_action"], "transmutation")
        self.assertEqual(state, before)

    def test_stale_and_clipboard_only_storage_never_proposes_destination(self):
        for change in ("old", "clipboard", "partial", "reference", "grid"):
            state = state_for_plan()
            snapshot = state["snapshots"]["4"]
            if change == "old": snapshot["finished"] = (AT - timedelta(minutes=11)).isoformat()
            elif change == "clipboard": snapshot["scan_mode"] = "clipboard"
            elif change == "partial": snapshot["records"].pop()
            elif change == "reference": snapshot["reference_id"] = "different"
            else: snapshot["grid"] = dict(first=[101,100],last=[651,650])
            job = make_plan(state, AT)["jobs"][0]
            self.assertIsNone(job["destination"], change)
            self.assertTrue(job["issues"], change)

    def test_unknown_cells_never_become_destinations(self):
        state = state_for_plan()
        for record in state["snapshots"]["4"]["records"]:
            record.update(status="Unread", visual=dict(empty_candidate=False))
        job = make_plan(state, AT)["jobs"][0]
        self.assertIsNone(job["destination"])
        self.assertIn("No unreserved visually empty storage cell", job["issues"])

    def test_finished_items_in_base_tab_are_protected(self):
        state = state_for_plan(base_count=1)
        record = state["snapshots"]["3"]["records"][0]
        record.update(raw=LIFE_EXAMPLE, item=identify(LIFE_EXAMPLE,"3"))
        plan = make_plan(state, AT)
        self.assertEqual(len(plan["protected"]), 1)
        self.assertIsNone(plan["jobs"][0]["source"])

    def test_one_cell_is_not_proposed_for_two_recipes(self):
        state = state_for_plan()
        product = copy.deepcopy(state["catalog"]["products"][0])
        product.update(id="other", name="Other product", notables=["Another notable"])
        state["catalog"]["products"].append(product)
        recipe = copy.deepcopy(state["catalog"]["recipes"][0])
        recipe.update(id="other-recipe", name="Other recipe", products=["other"])
        state["catalog"]["recipes"].append(recipe)
        jobs = make_plan(state, AT)["jobs"]
        self.assertEqual(len(jobs),2)
        self.assertNotEqual(jobs[0]["source"],jobs[1]["source"])
        self.assertNotEqual(jobs[0]["destination"],jobs[1]["destination"])

    def test_no_extra_job_when_stock_goal_met(self):
        state = state_for_plan()
        record = state["snapshots"]["4"]["records"][0]
        record.update(raw=LIFE_EXAMPLE,item=identify(LIFE_EXAMPLE,"4"),status="Read",visual=dict(empty_candidate=False))
        self.assertEqual(make_plan(state,AT)["jobs"],[])

    def test_recipe_without_enabled_assignment_is_reported(self):
        state = state_for_plan()
        state["catalog"]["recipes"][0]["enabled"] = False
        plan = make_plan(state,AT)
        self.assertEqual(plan["jobs"],[])
        self.assertEqual(plan["unassigned"][0]["id"],"life")

    def test_recipe_that_already_accepts_unwanted_item_does_not_recraft_it(self):
        state = state_for_plan(base_count=1)
        recipe = state["catalog"]["recipes"][0]["recipe"]
        recipe["rare_target_weight"] = 1
        raw = cluster(["Life from Death"])
        record = state["snapshots"]["3"]["records"][0]
        record.update(raw=raw,item=identify(raw,"3"))
        plan = make_plan(state,AT)
        self.assertIsNone(plan["jobs"][0]["source"])
        self.assertEqual(len(plan["rejected_bases"]),1)


class DiversificationTests(unittest.TestCase):
    def catalog(self, count=3, bases=3):
        state=state_for_plan(bases)
        original=state['catalog']['products'][0]
        original['storage_target']=3
        recipe=state['catalog']['recipes'][0]
        for i in range(1,count):
            product=copy.deepcopy(original)
            product.update(id='other'+str(i),name='Product '+str(i),notables=['Notable '+str(i)])
            state['catalog']['products'].append(product)
            assignment=copy.deepcopy(recipe)
            assignment.update(id='recipe'+str(i),name='Recipe '+str(i),products=[product['id']])
            state['catalog']['recipes'].append(assignment)
        return state

    def add_life_stock(self,state):
        record=state['snapshots']['4']['records'][0]
        record.update(raw=LIFE_EXAMPLE,item=identify(LIFE_EXAMPLE,'4'),status='Read',visual={'empty_candidate':False})

    def test_empty_product_gets_scarce_base_before_existing_stock_is_topped_up(self):
        state=self.catalog(count=2,bases=1);self.add_life_stock(state)
        jobs=make_plan(state,AT)['jobs']
        available=[j for j in jobs if j['status']=='Preview available']
        self.assertEqual(available[0]['recipe_id'],'recipe1')
        self.assertEqual(available[0]['priority_stock'],0)
        self.assertEqual(len(available),1)

    def test_active_listing_counts_as_finished_stock_but_sold_does_not(self):
        state=self.catalog(count=2,bases=1)
        state['workflow']={'listings':[{'product_id':'life','status':'listed'}]}
        self.assertEqual(make_plan(state,AT)['jobs'][0]['recipe_id'],'recipe1')
        state['workflow']['listings'][0]['status']='sold'
        self.assertEqual(make_plan(state,AT)['jobs'][0]['priority_product'],'life')

    def test_equal_stock_rotates_across_all_recipes(self):
        state=self.catalog()
        ids=[r['id'] for r in state['catalog']['recipes']]
        state['workflow']={'refill_served':{ids[0]:1,ids[1]:2}}
        self.assertEqual(make_plan(state,AT)['jobs'][0]['recipe_id'],ids[2])
        state['workflow']['refill_served'][ids[2]]=3
        self.assertEqual(make_plan(state,AT)['jobs'][0]['recipe_id'],ids[0])

    def test_product_without_eligible_base_does_not_block_other_refill(self):
        state=self.catalog(count=2,bases=1);self.add_life_stock(state)
        state['catalog']['recipes'][1]['filters']['family']='Unavailable family'
        jobs=[j for j in make_plan(state,AT)['jobs'] if j['status']=='Preview available']
        self.assertEqual(jobs[0]['priority_product'],'life')

    def test_alternate_outcomes_are_not_removed_from_shared_recipe(self):
        state=self.catalog(count=2)
        state['catalog']['recipes']=state['catalog']['recipes'][:1]
        state['catalog']['recipes'][0]['products'].append('other1')
        self.add_life_stock(state)
        before=copy.deepcopy(state['catalog']['recipes'][0])
        plan=make_plan(state,AT)
        self.assertEqual(plan['jobs'][0]['priority_product'],'other1')
        self.assertEqual(state['catalog']['recipes'][0],before)


if __name__ == "__main__":
    unittest.main()
