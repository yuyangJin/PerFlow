"""Render already computed share statistics as standalone Matplotlib PNG/SVG figures.

This renderer does not read traces, symbolize addresses, or run an application.
"""
import argparse
import colorsys
import hashlib
import json
from pathlib import Path
import re
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle


def plot_color(value):
    match=re.fullmatch(r'hsl\(([^,]+),([^%]+)%,([^%]+)%\)',value)
    if match:return colorsys.hls_to_rgb(float(match[1])/360,float(match[3])/100,float(match[2])/100)
    return value


def render(data,case,output,top):
    rows=sorted(case['functions'],key=lambda r:(-max(r['fixed_pct'],r['adaptive_pct']),r['function']))
    selected=[dict(row) for row in rows[:top]];tail=rows[top:]
    if tail:
        f=sum(row['fixed_pct'] for row in tail);a=sum(row['adaptive_pct'] for row in tail)
        selected.append(dict(function='Other ('+str(len(tail))+' functions)',fixed_pct=f,adaptive_pct=a,difference_pp=a-f,color='#cbd5e1'))
    colors=[plot_color(row.get('color',data['colors'].get(row['function'],'#94a3b8'))) for row in selected]
    plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'svg.fonttype':'none'})
    figure,axes=plt.subplots(1,2,figsize=(14,9),facecolor='#ffffff')
    figure.suptitle(case['app'].upper()+'  |  '+case['version']+'  |  fixed vs adaptive',fontsize=20,fontweight='bold',y=.96,color='#173447')
    figure.text(.5,.905,f"Full function distribution TV = {case['tv_pct']:.2f}%  |  {case['rank_count']} MPI ranks  |  weighted sample shares",ha='center',fontsize=12,color='#526b7e')
    for index,mode in enumerate(('fixed','adaptive')):
        ax=axes[index];ax.set_position([.035+index*.49,.385,.44,.46])
        _,_,texts=ax.pie([row[mode+'_pct'] for row in selected],colors=colors,startangle=90,counterclock=False,
            autopct=lambda value:f'{value:.1f}%' if value>=6.5 else '',pctdistance=.70,
            wedgeprops=dict(edgecolor='white',linewidth=1.4),textprops=dict(color='#173447',fontsize=11,fontweight='bold'))
        for text in texts:text.set_bbox(dict(facecolor='white',edgecolor='none',alpha=.75,pad=1.2))
        ax.set_title('Fixed 1000 Hz' if mode=='fixed' else 'Adaptive sampling',fontsize=16,pad=10,color='#173447')
        ax.set_aspect('equal')
    figure.text(.09,.332,'Function',fontsize=10,fontweight='bold',color='#526b7e')
    for x,label in ((.65,'Fixed'),(.79,'Adaptive'),(.93,'Change (pp)')):figure.text(x,.332,label,ha='right',fontsize=10,fontweight='bold',color='#526b7e')
    gap=min(.026,.21/max(1,len(selected)-1))
    label_font=12 if len(selected)<=9 else 10
    for index,(row,color) in enumerate(zip(selected,colors)):
        y=.303-index*gap
        figure.add_artist(Rectangle((.065,y-.004),.012,.014,transform=figure.transFigure,facecolor=color,edgecolor='none'))
        label=re.sub(r'\(.*','',row['function']) if not row['function'].startswith('Other ') else row['function']
        if len(label)>63:label=label[:60]+'...'
        figure.text(.09,y,label,fontsize=label_font,color='#173447')
        figure.text(.65,y,f"{row['fixed_pct']:.2f}%",ha='right',fontsize=label_font,color='#173447')
        figure.text(.79,y,f"{row['adaptive_pct']:.2f}%",ha='right',fontsize=label_font,color='#173447')
        figure.text(.93,y,f"{row['difference_pp']:+.2f}",ha='right',fontsize=label_font,color='#173447')
    figure.text(.065,.048,f"Top {min(top,len(rows))} common functions + Other; full TV is calculated before grouping. Collection job {case['collection_job']}.",fontsize=9,color='#647789')
    figure.text(.065,.025,'Fixed and adaptive are independent executions. Slice area is estimated occupancy, not directly timed function duration.',fontsize=9,color='#647789')
    stem=output/(case['app']+'-'+case['version'])
    figure.savefig(stem.with_suffix('.png'),dpi=160,facecolor='white')
    figure.savefig(stem.with_suffix('.svg'),facecolor='white')
    plt.close(figure)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--top',type=int,default=8,choices=[8,12])
    parser.add_argument('--replace',action='store_true',help='Replace previously rendered figures in the selected output directory')
    args=parser.parse_args();data=json.loads(args.data.read_text(encoding='utf-8'))
    args.output.mkdir(parents=True,exist_ok=args.replace)
    for case in data['cases']:render(data,case,args.output,args.top)
    manifest=dict(data_sha256=hashlib.sha256(args.data.read_bytes()).hexdigest(),renderer='Matplotlib',
        matplotlib_version=matplotlib.__version__,source_sha256=hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),figures=len(data['cases']),trace_analysis_performed=False)
    (args.output/'manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    print('SHARE_FIGURES_READY='+str(args.output))


if __name__=='__main__':main()
