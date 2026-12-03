"""Reuse stash reads only within one uninterrupted workflow input session."""
import time


def cell_image(image,row,column):
    left,right=round((column-1)*image.width()/12),round(column*image.width()/12)
    top,bottom=round((row-1)*image.height()/12),round(row*image.height()/12)
    return image.copy(left,top,right-left,bottom-top)


class StockReadCache:
    def __init__(self,clock=time.monotonic,max_age=1800):
        self.clock,self.max_age=clock,max_age
        self.tabs={}

    def invalidate(self,tab,row,column):
        self.tabs.get(str(tab),{}).get('cells',{}).pop((row,column),None)
        self.tabs.get(str(tab),{}).get('empty',{}).pop((row,column),None)

    def reusable(self,tab,first,second,visual,context):
        cached=self.tabs.get(tab,{})
        if cached.get('context')!=context: return {}
        result={}
        for cell,entry in cached.get('cells',{}).items():
            if not 0<=self.clock()-entry['copied']<self.max_age: continue
            if not visual[cell]['stable'] or visual[cell]['empty_candidate']: continue
            # Exact pixels, not icon similarity: an unexpected visual change
            # always gets a new clipboard read. Known mutations invalidate first.
            if all(cell_image(image,*cell)==entry['image'] for image in (first,second)):
                result[cell]=entry['raw']
        return result

    def reusable_empty(self,tab,first,second,visual,context):
        """Cells proven empty by two failed copies earlier in this run whose
        pixels are exactly unchanged in both captures."""
        cached=self.tabs.get(tab,{})
        if cached.get('context')!=context: return set()
        result=set()
        for cell,entry in cached.get('empty',{}).items():
            if not 0<=self.clock()-entry['checked']<self.max_age: continue
            if not visual[cell]['stable'] or visual[cell]['empty_candidate']: continue
            if all(cell_image(image,*cell)==entry['image'] for image in (first,second)):
                result.add(cell)
        return result

    def remember(self,tab,snapshot,image,context):
        if snapshot.get('state')!='Scan finished' or any(r['status']=='Unread' for r in snapshot['records']): return
        previous=self.tabs.get(tab,{}).get('cells',{})
        cells={}
        for record in snapshot['records']:
            if record['status']!='Read': continue
            cell=(record['row'],record['column'])
            copied=previous[cell]['copied'] if record.get('copy_reused') and cell in previous else self.clock()
            cells[cell]=dict(raw=record['raw'],image=cell_image(image,*cell),copied=copied)
        old_empty=self.tabs.get(tab,{}).get('empty',{})
        empty={}
        for record in snapshot['records']:
            # Only cells that needed copies to prove them empty; plain empty
            # cells already match the audited reference without any read.
            if record['status']!='Empty' or (record.get('visual') or {}).get('empty_candidate',True): continue
            cell=(record['row'],record['column'])
            checked=old_empty[cell]['checked'] if record.get('empty_reused') and cell in old_empty else self.clock()
            empty[cell]=dict(image=cell_image(image,*cell),checked=checked)
        self.tabs[tab]=dict(context=context,cells=cells,empty=empty)
