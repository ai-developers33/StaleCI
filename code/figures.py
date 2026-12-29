"""Draw the article's vector figures from the replay tables."""
import argparse
from pathlib import Path
import numpy as np
import pandas as pd
import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from gate import ROOT,git,commit,diff,hunks
from scenarios import agent_cases
import tempfile

ink='#183246';teal='#006E68';rust='#A04423';grey='#506273';rule='#D5DFE3'
plt.rcParams.update({'font.family':'DejaVu Sans','font.size':10,'pdf.fonttype':42,
                     'axes.labelcolor':ink,'xtick.color':grey,'ytick.color':ink,
                     'text.color':ink,'axes.spines.top':False,'axes.spines.right':False})
def export(fig,out,n):
    fig.savefig(out/f'figure{n}.pdf',metadata={'CreationDate':None,'ModDate':None})
    plt.close(fig)

def ranges(out):
    m,a,steps,p=next(j for j in agent_cases() if j[0]['task']=='lf_audit_ok' and j[0]['mode']=='R3')
    assert (m['agent'],m['session'],m['index'])==('A',0,16)
    with tempfile.TemporaryDirectory() as d:
        r=Path(d);git(r,'init','-q');b=commit(r,a,'base');q=commit(r,p,'candidate');h=commit(r,steps[-1],'tip')
        edits=[[v for f,v in hunks(diff(r,b,rev,u)) if f=='audit.py'] for rev,u in [(h,0),(q,3),(q,0)]]
    f,ax=plt.subplots(figsize=(7,2.28));f.subplots_adjust(left=.01,right=.99,bottom=.015,top=.99)
    ax.set_xlim(-3.3,9.55);ax.set_ylim(-.45,3.57);ax.axis('off')
    ax.text(-3.2,3.15,'Old file coordinates',weight='bold',fontsize=10)
    for i in range(1,7):ax.text(i,3.15,str(i),ha='center',fontsize=10,weight='bold')
    for j,(lbl,note) in enumerate([('Branch tip, U0','Line 2 changed'),('Patch, U3','Overlap'),('Patch, U0','Disjoint')]):
        y=2.45-j*.86
        ax.text(-3.2,y,lbl,va='center')
        col=[ink,rust,teal][j]
        for i in range(1,7):
            fc=col if i in edits[j] else '#EDF1F4'
            ax.add_patch(Rectangle((i-.475,y-.31),.95,.62,color=fc,lw=0))
            if i==(2 if j==0 else 5):ax.plot(i,y,'o',ms=5.4,c='white')
        ax.text(6.73,y,note,va='center',weight='bold',color=col,fontsize=9.5)
    ax.text(-3.2,-.15,'Dots mark edited lines. Shading includes context and one line of padding on each side.',fontsize=9,color=grey)
    export(f,out,1)

def effects(tables,out):
    d=pd.read_csv(tables/'contrasts.csv')
    d=d[(d.group=='main')&(d.measure=='balanced')&(d.cluster=='task')].set_index('other')
    labels={'file':'File veto','legacy':'Mixed context','post':'One hop','line':'Line veto','trial':'Trial merge','post_trial':'One hop + trial'}
    f,ax=plt.subplots(figsize=(7,3.0));f.subplots_adjust(left=.215,right=.695,bottom=.22,top=.84)
    ax.set_xlim(-1,22);ax.set_ylim(-.55,len(labels)-.45)
    ax.spines[['left','bottom']].set_visible(False)
    ax.set_xticks([0,5,10,15,20]);ax.tick_params(length=0,pad=6)
    ax.set_yticks(np.arange(6),list(labels.values())[::-1])
    ax.grid(axis='x',color=rule,lw=.8);ax.set_axisbelow(True);ax.axvline(0,c=ink,lw=.8)
    ax.text(-.425,1.10,'Comparator',transform=ax.transAxes,weight='bold')
    ax.text(0,1.10,'Hybrid minus comparator',transform=ax.transAxes,weight='bold')
    ax.text(1.03,1.10,'Difference [95% interval]',transform=ax.transAxes,weight='bold',fontsize=9.5)
    for y,k in enumerate(reversed(labels)):
        x,l,u=d.loc[k,['estimate','lower','upper']]
        ax.plot([l,u],[y,y],lw=2.2,c=teal,solid_capstyle='round')
        ax.plot(x,y,'o',ms=6.7,c=ink)
        ax.text(1.03,y,f'{x:.2f}  [{l:.2f}, {u:.2f}]',va='center',transform=ax.get_yaxis_transform(),fontsize=9.7)
    ax.set_xlabel('Balanced score per 100 stale opportunities',labelpad=7,fontsize=9.5)
    export(f,out,2)

def transfer(tables,out):
    d=pd.read_csv(tables/'policies.csv').set_index(['group','policy'])
    h=pd.read_csv(tables/'history.csv').iloc[0]
    f,axs=plt.subplots(1,4,figsize=(7.2,3.15),sharey=True)
    f.subplots_adjust(left=.198,right=.975,top=.75,bottom=.17,wspace=.3)
    ps=['file','legacy','line','hybrid','strict']
    for ax,g,title in zip(axs,['main','public','stress','history'],['Seeded','QuixBugs','Stress','History']):
        if g=='history':counts=[h[p] for p in ps];den=h.valid
        else:counts=[d.loc[(g,p),'green'] for p in ps];den=d.loc[(g,'all'),'green']
        for y,(p,v) in enumerate(zip(ps,counts)):
            y=4-y
            color=teal if p=='hybrid' else ink if p=='line' else grey
            ax.barh(y,100,color='#E7ECEE',height=.52);ax.barh(y,100*v/den,color=color,height=.52)
            ax.text(104,y,str(v),va='center',fontsize=8.6,weight='bold',color=color)
        ax.set_xticks([0,100],['0','100%']);ax.set_xlim(0,150)
        ax.set_yticks(range(5),['Strict','Hybrid','Line veto','Mixed context','File veto'])
        ax.tick_params(length=0,pad=2,labelsize=9)
        ax.spines[['left','bottom']].set_visible(False)
        ax.text(0,1.17,title,weight='bold',fontsize=10.2,transform=ax.transAxes)
        ax.text(0,1.045,f'of {den:,}',fontsize=9.3,transform=ax.transAxes,color=grey)
    export(f,out,3)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('--tables',type=Path,default=ROOT/'analysis')
    p.add_argument('--out',type=Path,default=ROOT/'paper'/'figures');args=p.parse_args()
    args.out.mkdir(exist_ok=True,parents=True)
    ranges(args.out);effects(args.tables,args.out);transfer(args.tables,args.out)
