"""Run-bound native technical reads, not prior quotes or fitted-part history."""
import hashlib,json,re
from datetime import datetime,timezone
from pathlib import Path

PATHS=frozenset({'/car/get-lcar-groups','/car/get-lcar-categ','/car/get-lcar-categories',
    '/car/get-lcar-subcat','/car/get-lcar-image','/car/getCategs','/car/getSubCategs',
    '/car/capacitati-umplere','/car/repair/getRepair','/car/repair/getRepairTime','/car/repair/getProd'})

def encoded(value):return json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':'))
def digest(value):return hashlib.sha256(encoded(value).encode()).hexdigest()

def literal_read(expression):
    """Only one pure read with an explicit JSON payload can be memoized.

    Vue-state-dependent expressions, navigation and commercial endpoints cannot
    share a cached answer just because their script text happens to repeat.
    """
    if re.search(r'location\s*\.|\.click\s*\(|document\.|section\.',expression):return None
    matches=list(re.finditer(r"\bpost\(\s*(['\"])(/[^'\"]+)\1\s*,\s*",expression))
    if len(matches)!=1 or matches[0][2] not in PATHS:return None
    try:payload,_=json.JSONDecoder().raw_decode(expression,matches[0].end())
    except ValueError:return None
    return (matches[0][2],payload) if isinstance(payload,dict) else None

def scrub(value,vin):
    if isinstance(value,dict):
        return {k:scrub(v,vin) for k,v in value.items()
            if not re.search(r'password|token|cookie|authorization|csrf|session|^ssd$|^s_id$',str(k),re.I)}
    if isinstance(value,list):return [scrub(v,vin) for v in value]
    if isinstance(value,str):
        return re.sub(re.escape(vin),'[VIN bound to frozen input]',value,flags=re.I) if vin else value
    return value

class NativeReads:
    def __init__(self,root,data,max_bytes=16_000_000,max_records=240):
        if 'references' in data:raise ValueError('Reference documents cannot enter the native read cache')
        self.root=Path(root);self.binding=digest(data);self.vin=data.get('vin') or ''
        self.max_bytes=max_bytes;self.max_records=max_records;self.used_bytes=0;self.records=0;self.hits=0;self.values={}

    def key(self,expression):
        read=literal_read(expression)
        if not read:return None
        path,payload=read
        if payload.get('vin') and str(payload['vin']).upper()!=self.vin.upper():return None
        # A caller may project .result.engOil while another requests the full
        # result for the same endpoint/payload. Those answers cannot share a
        # cache entry just because the HTTP request is identical.
        return digest([self.binding,path,payload,expression])

    def get(self,expression):
        key=self.key(expression)
        if key is not None and key in self.values:
            self.hits+=1
            return True,json.loads(self.values[key])
        return False,None

    def remember(self,expression,value):
        key=self.key(expression)
        if key is None or self.records>=self.max_records:return
        try:parsed=json.loads(value) if isinstance(value,str) else value
        except ValueError:return
        if not isinstance(parsed,(dict,list)):return
        path,payload=literal_read(expression)
        record=dict(source_path=path,request=scrub(payload,self.vin),response=scrub(parsed,self.vin),
            binding_sha256=self.binding,source_response_sha256=digest(parsed),
            captured_at=datetime.now(timezone.utc).isoformat(),kind='native_technical_response')
        raw=encoded(record).encode()
        if len(raw)>2_000_000 or self.used_bytes+len(raw)>self.max_bytes:return
        self.root.mkdir(parents=True,exist_ok=True)
        (self.root/(key+'.json')).write_bytes(raw)
        # Preserve the return type; no fitted-part selections or reference
        # document quantities enter this exact, within-run memoization.
        self.values[key]=encoded(value);self.records+=1;self.used_bytes+=len(raw)

    def summary(self):return dict(records=self.records,bytes=self.used_bytes,cache_hits=self.hits,
        binding_sha256=self.binding,kind='native_technical_responses_only')

    def remember_identity(self,value,request_expression=None):
        """Keep the verified native VIN response for offline fact inspection.

        This response is never memoized: VIN search may also establish the
        supplier's page context. Replay cannot replace that live action.
        """
        from urllib.parse import urlsplit,unquote
        link=urlsplit(str(value.get('link') or '')) if isinstance(value,dict) else None
        requested=None
        if request_expression:
            match=re.search(r'''\bpost\(\s*['"]/search/searchVin['"]\s*,\s*\{\s*(?:vin|"vin"|'vin')\s*:\s*''',request_expression)
            if match:
                try:requested,_=json.JSONDecoder().raw_decode(request_expression,match.end())
                except ValueError:pass
        bound=bool(self.vin and (isinstance(requested,str) and requested.upper()==self.vin.upper()
                    or link and self.vin.upper() in unquote(link.path).upper()))
        if (not link or link.scheme!='https' or link.hostname!='www3.eoriginal.ro'
                or not link.path.startswith('/auto/vin/') or not bound
                or not isinstance(value.get('td_catalog'),dict) or not isinstance(value.get('lx_catalog'),dict)):
            return
        record=dict(source_path='/search/searchVin',request={'vin':'[VIN bound to frozen input]','return_car':1},
            response=scrub(value,self.vin),binding_sha256=self.binding,source_response_sha256=digest(value),
            captured_at=datetime.now(timezone.utc).isoformat(),kind='native_identity_response_not_memoized')
        raw=encoded(record).encode()
        if self.records>=self.max_records or len(raw)>2_000_000 or self.used_bytes+len(raw)>self.max_bytes:return
        self.root.mkdir(parents=True,exist_ok=True)
        (self.root/(digest([self.binding,'native_identity',self.records])+'.json')).write_bytes(raw)
        self.records+=1;self.used_bytes+=len(raw)
