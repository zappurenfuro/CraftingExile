"""Packaged-runtime verification, without desktop input."""
import json
import sys
import threading
from pathlib import Path
from .demo import DEMO_ITEMS, DEMO_RECIPE
from .runner import ReplayBackend, run_craft
from .storage import asset_path


def main():
    from . import __version__
    report={"version":__version__,"live_input":False,"checks":{}}
    try:
        settings={"max_actions":10,"currency_limit":10,"start_delay":0}
        backend=ReplayBackend(DEMO_ITEMS)
        result=run_craft(backend,DEMO_RECIPE,[(0,0)],settings)
        assert result["status"]=="success" and result["currency_used"]==2,result
        assert [a[0] for a in backend.actions]==["transmutation","alteration"]
        report["checks"]["basic_replay"]=result
        exact=asset_path("regression-life-from-death.txt").read_text(encoding="utf-8")
        wrong=exact.replace("Life from Death","Feasting Fiends")
        backend=ReplayBackend([wrong,exact,wrong])
        result=run_craft(backend,DEMO_RECIPE,[(0,0)],settings)
        assert result["status"]=="success" and result["currency_used"]==1,result
        assert backend.read_item()==exact
        report["checks"]["user_unscalable_annotation_stop"]=result
        result=run_craft(ReplayBackend([exact]),DEMO_RECIPE,[(0,0)],settings)
        assert result["status"]=="success" and result["currency_used"]==0,result
        report["checks"]["user_existing_match_zero_spend"]=result
        class ConsumedReplay(ReplayBackend):
            def verify_unchanged_consumption(self, key, position=None):
                return key == "alteration"
        backend=ConsumedReplay([wrong,wrong,exact])
        result=run_craft(backend,DEMO_RECIPE,[(0,0)],settings)
        assert result["status"]=="success" and result["currency_used"]==2,result
        report["checks"]["verified_identical_roll_recovery"]=result
        result=run_craft(ReplayBackend([wrong,wrong,exact]),DEMO_RECIPE,[(0,0)],settings)
        assert result["status"]=="error" and result["currency_used"]==1,result
        report["checks"]["unconfirmed_identical_roll_stops"]=result
        from .core import parse_item,decide
        full_prefix=exact.replace("Rarity: Magic\nNotable Medium Cluster Jewel","Rarity: Rare\nSpirit Ornament\nMedium Cluster Jewel")
        full_prefix+='\n{ Prefix Modifier "Other" (Tier: 1) }\n1 Added Passive Skill is Feasting Fiends\n'
        required=[dict(text="1 Added Passive Skill is "+name,affix="P",weight=1) for name in ("Life from Death","Blessed Rebirth")]
        slot_recipe=dict(mode="regal",method="alteration",magic_rules=required,rare_rules=required,magic_target_weight=1,rare_target_weight=2,exalt=True,exalt_min=1,exalt_affix="P",allow_scour=True)
        blocked=decide(parse_item(full_prefix),slot_recipe)
        assert blocked.action=="scouring" and "no open prefix" in blocked.reason,blocked
        report["checks"]["full_prefix_skips_exalt"]={"action":blocked.action,"reason":blocked.reason}
        normal_copy=asset_path("regression-normal-copy.txt").read_text(encoding="utf-8")
        parsed=parse_item(normal_copy)
        assert (parsed.prefix_count,parsed.suffix_count)==(2,2)
        result=run_craft(ReplayBackend([normal_copy]),slot_recipe,[(0,0)],settings)
        assert result["status"]=="success" and result["currency_used"]==0,result
        report["checks"]["user_normal_copy_retains_affix_checks"]=result
        rare=DEMO_ITEMS[-1].replace("Rarity: Magic\nReviving Medium Cluster Jewel", "Rarity: Rare\nSpirit Ornament\nMedium Cluster Jewel")+'''{ Suffix Modifier "of Fire" (Tier: 2) }
+30% to Fire Resistance
'''
        rule=DEMO_RECIPE["rules"][0]
        regal=dict(DEMO_RECIPE,mode="regal",magic_rules=[rule],rare_rules=[],regal_group=True,
                   group_rules=[rule,dict(text="+#% to Fire Resistance",value="30",tier="",weight=1,affix="S",group=1)])
        backend=ReplayBackend([DEMO_ITEMS[-1],rare])
        result=run_craft(backend,regal,[(0,0)],settings)
        assert result["status"]=="success" and result["counts"]=={"regal":1},result
        report["checks"]["regal_group_replay"]=result
        frames={(0,0):DEMO_ITEMS,(20,0):DEMO_ITEMS}
        result=run_craft(ReplayBackend(frames),DEMO_RECIPE,list(frames),dict(settings,currency_limit=3))
        assert result["status"]=="stopped" and result["currency_used"]==3 and result["completed"]==1,result
        report["checks"]["chain_limit"]=result
        catalog=json.loads(asset_path("mod_catalog.json").read_text(encoding="utf-8"))
        assert len(catalog)>2000
        report["checks"]["bundled_catalog_entries"]=len(catalog)
        report["passed"]=True
    except Exception as exc:
        report["passed"]=False;report["error"]=str(exc)
    if "--report" in sys.argv:
        destination=Path(sys.argv[sys.argv.index("--report")+1]);destination.parent.mkdir(parents=True,exist_ok=True)
        destination.write_text(json.dumps(report,indent=2),encoding="utf-8")
    if sys.stdout is not None:print(json.dumps(report,indent=2))
    return 0 if report["passed"] else 1
