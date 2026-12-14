"""Small nonnegative work/throughput models, independent of a held-out run.

Geometric features describe a cubic process grid. Cost features multiply
estimated instructions/cache events by calibrated unit costs and locality
occupancy; elapsed time is never regressed directly on process count.
"""
import itertools
import math


def solve(matrix,rhs):
    n=len(rhs); rows=[list(row)+[value] for row,value in zip(matrix,rhs)]
    for col in range(n):
        pivot=max(range(col,n),key=lambda r:abs(rows[r][col]))
        if abs(rows[pivot][col])<1e-12: return None
        rows[col],rows[pivot]=rows[pivot],rows[col]
        scale=rows[col][col]; rows[col]=[v/scale for v in rows[col]]
        for r in range(n):
            if r==col: continue
            scale=rows[r][col]; rows[r]=[a-scale*b for a,b in zip(rows[r],rows[col])]
    return [r[-1] for r in rows]


def nnls(features,values,weights=None):
    """Enumerate active sets; intended for <=4 physical cost coefficients."""
    if not features or len(features)!=len(values): raise ValueError('Empty/mismatched calibration')
    width=len(features[0]); weights=weights or [1.0]*len(values)
    best=([0.0]*width,sum(w*y*y for y,w in zip(values,weights)))
    for count in range(1,min(width,len(features))+1):
        for columns in itertools.combinations(range(width),count):
            matrix=[[sum(w*x[i]*x[j] for x,w in zip(features,weights)) for j in columns] for i in columns]
            rhs=[sum(w*x[i]*y for x,y,w in zip(features,values,weights)) for i in columns]
            coefficients=solve(matrix,rhs)
            if coefficients is None or min(coefficients)<-1e-9: continue
            full=[0.0]*width
            for col,value in zip(columns,coefficients): full[col]=max(0.0,value)
            error=sum(w*(sum(a*b for a,b in zip(x,full))-y)**2 for x,y,w in zip(features,values,weights))
            if error<best[1]: best=(full,error)
    return best[0]


def locality_load(processes,cores_per_domain,rank=None):
    if cores_per_domain<1 or processes<1: raise ValueError('Invalid locality geometry')
    if rank is not None:
        return min(cores_per_domain,processes-(rank//cores_per_domain)*cores_per_domain)
    full,tail=divmod(processes,cores_per_domain)
    return (full*cores_per_domain**2+tail**2)/processes


def geometry(processes,cores_per_domain):
    side=round(processes**(1/3))
    if side**3!=processes: raise ValueError('grid3d requires a cubic process count')
    fraction=1-1/side
    return [1.0,1/processes,6*fraction,12*fraction**2,8*fraction**3,
            locality_load(processes,cores_per_domain)/cores_per_domain]


QUANTITY_FEATURES=['bulk','root_fraction','face_neighbors','edge_neighbors','corner_neighbors','locality_load']


def fit_quantity(processes,values,cores_per_domain,cache_events=False):
    if len(processes)<3 or len(processes)!=len(values): raise ValueError('Need at least three training scales')
    unit=max(max(values),1.0); normalized=[v/unit for v in values]
    width=6 if cache_events else 5
    candidates=[]
    # Small active sets permit leave-one-scale-out validation. A grid-specific
    # feature is a work descriptor, not a polynomial chosen on elapsed time.
    for size in range(1,min(3,len(processes)-1)+1):
        for columns in itertools.combinations(range(width),size):
            xs=[[geometry(p,cores_per_domain)[i] for i in columns] for p in processes]
            errors=[]
            for hold in range(len(processes)):
                coef=nnls([x for i,x in enumerate(xs) if i!=hold],
                          [y for i,y in enumerate(normalized) if i!=hold])
                pred=sum(a*b for a,b in zip(xs[hold],coef))
                errors.append((pred-normalized[hold])/max(abs(normalized[hold]),0.01))
            score=math.sqrt(sum(e*e for e in errors)/len(errors))
            candidates.append((score,columns,xs))
    best=min(candidates,key=lambda c:(c[0],len(c[1])))
    # Prefer a simpler quantity law when its validation error is effectively
    # indistinguishable, without consulting any target-scale measurements.
    eligible=[c for c in candidates if c[0]<=best[0]+0.002]
    score,columns,xs=min(eligible,key=lambda c:(len(c[1]),c[0]))
    return dict(columns=list(columns),features=[QUANTITY_FEATURES[i] for i in columns],
                coefficients=nnls(xs,normalized),unit=unit,cv_relative_error=score,
                cores_per_domain=cores_per_domain,training_processes=list(processes))


def predict_quantity(model,processes):
    row=geometry(processes,model['cores_per_domain'])
    return max(0.0,model['unit']*sum(row[i]*c for i,c in zip(model['columns'],model['coefficients'])))


def cost_features(instructions,misses,load):
    return [instructions/1e9,instructions*load/32e9,misses/1e8,misses*load/32e8]


def fit_cost(samples):
    """Calibrate nonnegative instruction/cache costs with scale-block CV.

    samples: p, instructions, cache_misses, load, seconds. The target run is
    not an argument. Callers may fit one calibration per application phase.
    """
    scales=sorted({s['p'] for s in samples})
    if len(scales)<2: raise ValueError('Need multiple calibration scales')
    families=[(0,),(0,1),(0,2),(0,3),(0,1,2),(0,2,3),(0,1,2,3)]
    multiplicities={p:sum(s['p']==p for s in samples) for p in scales}
    weights=[1/multiplicities[s['p']] for s in samples]
    xs=[cost_features(s['instructions'],s['cache_misses'],s['load']) for s in samples]
    ys=[s['seconds'] for s in samples]
    scores=[]
    for cols in families:
        errors=[]
        for scale in scales:
            train=[i for i,s in enumerate(samples) if s['p']!=scale]
            coef=nnls([[xs[i][j] for j in cols] for i in train],[ys[i] for i in train],[weights[i] for i in train])
            test=[i for i,s in enumerate(samples) if s['p']==scale]
            errors.append(sum(((sum(xs[i][j]*c for j,c in zip(cols,coef))-ys[i])/max(ys[i],1e-6))**2 for i in test)/len(test))
        scores.append((math.sqrt(sum(errors)/len(errors)),cols))
    score,columns=min(scores,key=lambda c:(c[0],len(c[1])))
    coefficients=nnls([[x[i] for i in columns] for x in xs],ys,weights)
    # Hardware contention need not be linear in occupancy. Calibrate unit
    # instruction/cache costs at measured locality loads, then interpolate
    # coefficients (not application runtime versus P). Above a full domain,
    # use its calibrated capacity rather than extrapolating growing cost.
    anchors=[]
    for load in sorted({s['load'] for s in samples}):
        rows=[s for s in samples if s['load']==load]
        anchors.append(dict(load=load,coefficients=nnls(
            [[s['instructions']/1e9,s['cache_misses']/1e8] for s in rows],
            [s['seconds'] for s in rows])))
    return dict(columns=list(columns),coefficients=coefficients,cv_relative_error=score,
                training_processes=scales,unit_cost_anchors=anchors)


def predict_cost(model,instructions,misses,load):
    anchors=model.get('unit_cost_anchors')
    if anchors:
        lower=max((a for a in anchors if a['load']<=load),key=lambda a:a['load'],default=anchors[0])
        upper=min((a for a in anchors if a['load']>=load),key=lambda a:a['load'],default=anchors[-1])
        fraction=(load-lower['load'])/(upper['load']-lower['load']) if upper['load']!=lower['load'] else 0.0
        coefficients=[a+(b-a)*fraction for a,b in zip(lower['coefficients'],upper['coefficients'])]
        return max(0.0,coefficients[0]*instructions/1e9+coefficients[1]*misses/1e8)
    row=cost_features(instructions,misses,load)
    return max(0.0,sum(row[i]*c for i,c in zip(model['columns'],model['coefficients'])))
