#!/usr/bin/env python3
"""Non-sales / ops-lane scan across all monitored employer ATS boards. Read-only.
Remote US or Nashville only, base $75K+ (guaranteed base only; unlabeled ranges flagged)."""
import argparse, collections, json, re, time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import watch, targeted_scan as ts

GROUPS = {
 "sales-ops": ["sales operations","sales ops","revenue operations","revenue ops","revops","gtm operations","go-to-market operations","gtm ops","business operations","sales strategy","sales analyst","revenue analyst","sales support","sales coordinator","account operations","commercial operations","sales systems","revenue systems","sales planning","revenue strategy"],
 "lead-ops": ["lead operations","lead ops","lead management","inbound operations","lead routing","lead qualification","demand operations","lead response","speed to lead","lead specialist","inbound specialist"],
 "gtm-engineer": ["gtm engineer","go-to-market engineer","gtm automation","sales automation","gtm systems","revenue automation","growth engineer","gtm analyst"],
 "crm-admin": ["crm administrator","crm admin","salesforce admin","hubspot admin","crm analyst","crm specialist","crm coordinator","business systems analyst","systems analyst","sales tools","salesforce analyst","revenue technology","sales technology","gtm tools"],
 "enablement": ["sales enablement","revenue enablement","sales training","training coordinator","learning and development coordinator","customer education","enablement specialist","enablement coordinator","enablement analyst"],
 "ai-automation": ["ai automation","ai operations","ai specialist","automation specialist","automation analyst","ai enablement","ai implementation","ai workflow","ai trainer","prompt engineer","ai solutions","ai deployment","applied ai","ai strategist","ai analyst","ai operations specialist"],
 "conversation": ["conversation designer","conversational","chatbot","ai conversation","conversation design","voice ai"],
 "marketing-ops": ["marketing operations","marketing ops","demand generation","demand gen","lead generation","marketing automation","growth operations","lifecycle marketing","marketing technology","martech","campaign operations","marketing analyst"],
 "implementation": ["implementation specialist","implementation consultant","implementation coordinator","implementation analyst","onboarding specialist","onboarding coordinator","customer onboarding","onboarding analyst","solutions consultant","associate solutions","deployment specialist","technical onboarding"],
 "deal-desk": ["deal desk","deal operations","contract specialist","contracts specialist","order management","quote to cash","sales finance","pricing analyst","pricing specialist","revenue accounting"],
 "recruiting": ["recruiter","recruiting coordinator","talent acquisition coordinator","talent acquisition specialist","sourcer","talent partner"],
 "biz-ops-new": ["business analyst","operations analyst","operations associate","operations specialist","operations coordinator","program coordinator","project coordinator","program associate","partner operations","partnerships coordinator","partner coordinator","channel operations","customer operations","support operations","customer experience specialist","customer support","technical support","support specialist","product specialist","product operations","product support","data analyst","analytics associate","analytics specialist","strategy and operations","strategy & operations","business operations associate","account support","client operations","dealer support","dealer operations","dealer onboarding","revenue cycle","quality assurance analyst","knowledge manager","community specialist","trust and safety","fraud analyst","risk analyst","compliance analyst","underwriting assistant","claims specialist","customer care specialist"],
}
DEALER_CO = ["cdk","mykaarma","roadster","carnow","conversica","podium","tekion","dealertrack","cox automotive","dealer inspire","dealerinspire","fullpath","purecars","steer","autoleap","shopmonkey","tekmetric","carfax","cars.com","cargurus","autotrader","edmunds","carvana","tradepending","dealersocket","spyne","dealerpeak","carsforsale","vinsolutions","carwars","cardealershipguy","dealer.com","lotlinx","automotive","motive","unity","cobalt","kbb"]
SALES_EXCL = ["account executive","sales development","business development","sdr","bdr","inside sales","account manager","customer success manager","csm","vip host","territory","sales representative","sales rep","sales consultant","sales associate"]
SENIOR = ["director","vp ","vice president","head of","principal","staff ","senior","sr.","sr ","lead ","intern","chief","president","supervisor","team lead","tech lead","ii ","iii","iv ","level 2","level 3","architect","executive assistant","evp","cfo"]
def classify(title, company):
    s=" "+title.lower()+" "
    if any(x in s for x in SENIOR) and not "lead operations" in s and not "lead management" in s and not "lead generation" in s and not "lead routing" in s and not "lead qualification" in s and not "lead response" in s and not "lead specialist" in s:
        return None
    if re.search(r"\b(?:EMEA|APAC|LATAM|DACH)\b", title, re.I): return None
    for g,pats in GROUPS.items():
        if any(p in s for p in pats):
            if any(x in s for x in SALES_EXCL) and g not in ("sales-ops","enablement","lead-ops"): 
                # allow 'sales operations' etc. but not pure sales titles
                if not any(p in s for p in pats): return None
            if g=="biz-ops-new" and any(x in s for x in ("software engineer","nurse","clinical","warehouse","driver","mechanic","technician","pharmac","accountant","paralegal","teacher","attorney","counsel")): return None
            return g
    cl=company.lower()
    if any(d in cl for d in DEALER_CO[:-5]) and re.search(r"specialist|coordinator|analyst|associate|representative|support|operations|onboarding|trainer|implementation", s) and not any(x in s for x in SALES_EXCL):
        return "dealer-tech"
    return None

def evaluate(kind, j, now, days):
    desc=j.get("desc") or ""
    if len(desc)<200 and j.get("detail"):
        try: desc=j["detail"]() or ""
        except Exception: pass
    d=ts.describe_job(j,desc,kind,days,now,"ops")
    pay=ts.pay_evidence(desc,str(j.get("pay") or ""))
    base,amb,ote=pay["base"],pay["ambiguous"],pay["ote"]
    hard=[h for h in d["hard_exclusions"] if not h.startswith("required degree") and not h.startswith("base below $55k") and not h.startswith("total compensation")]
    iss=[q for q in d["questions"] if not q.startswith("guaranteed base") and not q.startswith("OTE/total") and not q.startswith("salary/OTE") and not q.startswith("base range extends") and not q.startswith("outbound mix")]
    if re.search(r"(?:bachelor|college degree)", desc, re.I): iss.append("degree wording (not a reason to skip)")
    if re.search(r"\b(?:cold.call|outbound)\b", desc, re.I): iss.append("mentions outbound/cold calling")
    status="UNKNOWN"
    if base:
        bmin=min(v[0] for v in base); bmax=max(v[1] for v in base)
        if bmax<75000: hard.append("base below $75k"); status="LOW"
        elif bmin<75000: iss.append("base range starts under $75k"); status="PARTIAL"
        else: status="OK"
    elif amb:
        amax=max(v[1] for v in amb)
        if amax<75000: hard.append("pay range below $75k"); status="LOW"
        else: iss.append("pay range unlabeled (base vs OTE unclear)"); status="UNLABELED"
    elif ote:
        if max(v[1] for v in ote)<75000: hard.append("OTE below $75k"); status="LOW"
        else: status="OTE_ONLY"
    else:
        iss.append("pay not listed")
    disp="REJECT" if hard else ("REVIEW" if status=="OK" else "VERIFY")
    d.update(hard_exclusions=hard,questions=sorted(set(iss)),disposition=disp,pay_status=status)
    return d

def main():
    p=argparse.ArgumentParser(); p.add_argument("--days",type=int,default=30); p.add_argument("--output",default="ops_results.json"); p.add_argument("--company",default="")
    a=p.parse_args()
    now=time.time()
    auto=watch.load_json(watch.AUTO_PATH,{})
    boards=watch.board_list(auto)
    blocked=set()  # do not hide previously seen companies in this lane
    def get(item):
        k,e=item
        if a.company and a.company.lower() not in e[0].lower(): return k,e,[],None
        try: return k,e,watch.ADAPTERS[k][0](e[0],*e[1:]),None
        except Exception as ex: return k,e,[],str(ex)[:140]
    with ThreadPoolExecutor(max_workers=8) as pool: br=list(pool.map(get,boards))
    cands=[]; seen=set(); errs=[]; total=0
    for k,e,jobs,err in br:
        if err: errs.append("%s (%s): %s"%(e[0],k,err)); continue
        total+=len(jobs)
        for j in jobs:
            g=classify(j.get("title",""),j["company"])
            if not g: continue
            if not watch.loc_ok(j.get("location","")): continue
            key=(j["company"].lower(),j["title"].lower().strip(),j.get("location","").lower().strip())
            if key in seen: continue
            seen.add(key); cands.append((k,j,g))
    def ev(c):
        k,j,g=c
        r=evaluate(k,j,now,a.days); r["group"]=g; return r
    with ThreadPoolExecutor(max_workers=8) as pool: res=list(pool.map(ev,cands))
    order={"REVIEW":0,"VERIFY":1,"REJECT":2}
    res.sort(key=lambda x:(order[x["disposition"]],x["group"],x["company"].lower()))
    cnt=collections.Counter(x["disposition"] for x in res)
    Path(a.output).write_text(json.dumps({"checked_utc":datetime.fromtimestamp(now,timezone.utc).isoformat(),"boards":len(boards),"jobs_seen":total,"candidates":len(res),"counts":dict(cnt),"errors":errs,"results":res},indent=1))
    print("OPS-SUMMARY boards=%s jobs_seen=%s candidates=%s review=%s verify=%s reject=%s errors=%s"%(len(boards),total,len(res),cnt["REVIEW"],cnt["VERIFY"],cnt["REJECT"],len(errs)))
    for r in res:
        if r["disposition"]=="REJECT": continue
        print("OPS|%s|%s|%s|%s|%s|base=%s|amb=%s|ote=%s|yrs=%s|age=%s|%s|%s"%(r["disposition"],r["group"],r["company"],r["title"],r["location"],r["base_ranges"],r["ambiguous_pay_ranges"],r["ote_ranges"],r["years_requested"],r["age_days"],"; ".join(r["questions"][:4]),r["official_posting"]),flush=True)
    return 0
if __name__=="__main__": raise SystemExit(main())
