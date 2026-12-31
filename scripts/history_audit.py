"""Capture source histories and rebuild every calculable signal by observation date."""
import json, math, sqlite3
from contextlib import closing
from pathlib import Path
from dataclasses import replace, asdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, datetime
from .utils import Metric, OUTPUT_DIR

def hydrate(metrics):
    from .fetchers import fetch_treasury_par_yield_curve, fetch_treasury_par_real_yield_curve
    cache=OUTPUT_DIR.parent/'.workbuddy/cache/treasury_history'
    cache.mkdir(parents=True,exist_ok=True)
    jobs=[]; historical={}; failures=[]
    # The local clock may already be in January while the latest U.S. curve is
    # still dated December. Include FRED observations when deciding which year
    # should already have data, even when the Treasury endpoint is unavailable.
    nominal = {"DGS3MO", "DGS1", "DGS2", "DGS3", "DGS5", "DGS7", "DGS10"}
    real = {"DFII5", "DFII7", "DFII10"}
    def annual(kind, year, last_year):
        path=cache/f'{kind}_{year}.json'
        if year < last_year and path.exists():return json.loads(path.read_text(encoding='utf-8'))
        result=(fetch_treasury_par_yield_curve if kind=='nominal' else fetch_treasury_par_real_yield_curve)(year)
        if not result:raise RuntimeError(f'Treasury {kind} {year} unavailable')
        result={k:asdict(v) for k,v in result.items()}
        if year < last_year:path.write_text(json.dumps(result,ensure_ascii=False),encoding='utf-8')
        return result
    with ThreadPoolExecutor(max_workers=6) as pool:
        for kind, start, ids in [('nominal', 1990, nominal), ('real', 2003, real)]:
            last_year = max((date.fromisoformat(m.as_of).year for m in metrics
                             if m.id in ids and m.as_of and m.value is not None), default=start-1)
            for year in range(start, last_year+1):jobs.append(pool.submit(annual,kind,year,last_year))
        for f in as_completed(jobs):
            try:
                for mid,row in f.result().items():historical.setdefault((mid,row['source']),[]).extend(row.get('extra',{}).get('history',[]))
            except Exception as e:failures.append(str(e))
    for m in metrics:
        if m.id in ('T10Y2Y','T10Y3M') and m.source.startswith('Treasury.gov'):
            a={r['date']:r['value'] for r in historical.get(('DGS10',m.source),[])}
            b={r['date']:r['value'] for r in historical.get(('DGS2' if m.id=='T10Y2Y' else 'DGS3MO',m.source),[])}
            historical[(m.id,m.source)]=[{'date':d,'value':a[d]-b[d]} for d in sorted(a.keys()&b.keys())]
        extra=historical.get((m.id,m.source),[])
        if extra:
            points={r['date']:r['value'] for r in extra if r['date']<=m.as_of}
            points.update({r['date']:r['value'] for r in m.extra.get('history',[]) if r['date']<=m.as_of})
            m.extra['history']=[{'date':d,'value':v} for d,v in sorted(points.items())]
            if m.previous is None and m.value is not None and m.as_of in points:
                prior_day = max((day for day in points if day < m.as_of), default=None)
                if prior_day is not None:
                    m.previous_as_of, m.previous = prior_day, points[prior_day]
                    m.change = m.value - m.previous
        m.extra['history_download_failures']=failures if m.source.startswith('Treasury.gov') else []
    return metrics

def rebuild_and_audit(metrics,signals,db_path):
    from .analysis import _build_canonical_metrics
    from . import signals as engine
    canonical,_=_build_canonical_metrics(metrics)
    selected=[]; report=[]; all_dates=set()
    for f in canonical:
        matches=[m for m in metrics if m.id==f['id'] and m.source==f['source'] and m.as_of==f['as_of']]
        if not matches:continue
        m=matches[0]; points={}
        for r in m.extra.get('history',[]):
            d,v=r.get('date'),r.get('value')
            if d and d<=m.as_of and isinstance(v,(int,float)) and math.isfinite(v):points[d]=v
        if m.value is not None and m.as_of:points[m.as_of]=m.value
        rows=sorted(points.items());all_dates.update(points)
        selected.append((m,rows,points))
        report.append({'kind':'metric','id':m.id,'source':m.source,'observations':len(rows),'first':rows[0][0] if rows else None,'last':rows[-1][0] if rows else None,'status':'history_available' if len(rows)>1 else 'missing_history','source_failures':m.extra.get('history_download_failures',[])})
    from .incremental_rebuild import plan_rebuild, save_state
    state_path=Path(db_path).parent/'history_incremental_state.json'
    state,full,cutoff=plan_rebuild(selected,signals,state_path)
    counts={}; first={};last={}; previous={};index={m.id:0 for m,_,_ in selected}
    with closing(sqlite3.connect(db_path)) as c, c:
        if not c.execute('SELECT COUNT(*) FROM derived_signals_ts').fetchone()[0]:full=True
        if full:
            c.execute('DELETE FROM derived_signals_ts')
        elif cutoff:
            for sid,value in c.execute('SELECT signal_id,value FROM derived_signals_ts WHERE as_of < ? ORDER BY as_of',(cutoff,)):
                previous[sid]=value
            c.execute('DELETE FROM derived_signals_ts WHERE as_of >= ?',(cutoff,))
        days=[day for day in sorted(all_dates) if full or cutoff and day>=cutoff]
        print(f'[history] rebuilding {len(days)} observation dates; mode={"full" if full else "incremental"}; from={cutoff if not full else "beginning"}',flush=True)
        for day in days:
            current=[]
            for m,rows,points in selected:
                if day not in points:continue
                i=index[m.id]
                while i<len(rows) and rows[i][0]<day:i+=1
                index[m.id]=i
                prev=rows[i-1] if i else (None,None)
                current.append(replace(m,as_of=day,value=points[day],previous_as_of=prev[0],previous=prev[1],change=points[day]-prev[1] if prev[1] is not None else None,extra={'history':[]}))
            computed,_,_=engine.derive_signals(current)
            for s in computed:
                if s.id in {'SOFR_ANCHOR','SOFR_VOLUME_IMPACT'} and not any(m.id=='IORB' for m in current):continue
                if s.value is None or s.as_of!=day:continue
                p=previous.get(s.id); ch=s.value-p if p is not None else None
                c.execute('INSERT INTO derived_signals_ts(signal_id,signal_name,as_of,value,previous,change,unit,severity,snapshot_file,ingested_at) VALUES(?,?,?,?,?,?,?,?,?,?)',(s.id,s.name,day,s.value,p,ch,s.unit,'','history_rebuild',datetime.now().isoformat()))
                previous[s.id]=s.value
        for sid,n,start,end in c.execute('SELECT signal_id,COUNT(*),MIN(as_of),MAX(as_of) FROM derived_signals_ts WHERE value IS NOT NULL GROUP BY signal_id'):
            counts[sid]=n;first[sid]=start;last[sid]=end
    save_state(state_path,state)
    for s in signals:report.append({'kind':'derived','id':s.id,'observations':counts.get(s.id,0),'first':first.get(s.id),'last':last.get(s.id),'status':'history_available' if counts.get(s.id,0)>1 else 'missing_history','note':'按共同观测日期计算；依赖缺失不补零、不用当前值回填。'})
    jpy=OUTPUT_DIR/'latest/jpy_carry_history.json'
    if jpy.exists():
        for mid,rows in json.loads(jpy.read_text(encoding='utf-8')).get('jpy_carry',{}).get('history',{}).items():
            valid=sorted({r['date'] for r in rows if isinstance(r,dict) and r.get('date') and isinstance(r.get('value'),(int,float))})
            report.append({'kind':'jpy','id':mid,'source':'JPY captured sources; see payload provenance','observations':len(valid),'first':valid[0] if valid else None,'last':valid[-1] if valid else None,'status':'history_available' if len(valid)>1 else 'missing_history'})
    with closing(sqlite3.connect(db_path)) as c, c:
        for mid,n,start,end in c.execute('SELECT series_id,COUNT(*),MIN(as_of),MAX(as_of) FROM jpy_carry_series_ts WHERE value IS NOT NULL GROUP BY series_id'):
            report=[r for r in report if not(r['kind']=='jpy' and r['id']==mid)]
            report.append({'kind':'jpy','id':mid,'source':'JPY captured database; source provenance in payload','observations':n,'first':start,'last':end,'status':'history_available' if n>1 else 'missing_history'})
    result={'scope':'全部本次canonical指标及全部派生信号；向官方源回抓可用历史，逐项列出缺口，不保证源端不存在未发布/停更资料。','series':report,'missing':[r['id'] for r in report if r['status']=='missing_history'],'treasury_failures':sorted(set(e for r in report for e in r.get('source_failures',[]))), 'rebuild':{'mode':'full' if full else 'incremental','from':None if full else cutoff,'observation_dates':len(days)}}
    OUTPUT_DIR.mkdir(exist_ok=True,parents=True)
    (OUTPUT_DIR/'history_coverage.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(f'[history] {len(report)} series audited; {len(result["missing"])} gaps',flush=True)
    return result
