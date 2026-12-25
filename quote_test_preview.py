"""Local laboratory preview, bound to loopback with supplier execution disabled."""
import argparse
import json
import os
from pathlib import Path
import sqlite3

from fastapi import FastAPI,HTTPException
import uvicorn
import quote_test_lab as lab
from quote_test_routes import install


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--root',required=True);parser.add_argument('--seed');parser.add_argument('--mirror');parser.add_argument('--port',type=int,default=8931)
    args=parser.parse_args();root=Path(args.root).resolve();os.environ['ALBATROS_QUOTE_LAB_PREVIEW']='true'
    db=root/'quote_test_lab'/'laboratory.sqlite3'
    if args.seed and not lab.dashboard(db)['batches']:
        source=json.loads(Path(args.seed).read_text(encoding='utf-8'));batch=lab.create_batch(db,'Lot pilot · 20 devize DSM · copie 12.10.2026')
        connection=sqlite3.connect(Path(args.mirror).resolve().as_uri()+'?mode=ro',uri=True) if args.mirror else None
        try:
            for c in source['cases']:
                registration=''
                if connection:
                    found=connection.execute('select registration from transactions where id=? and vin=?',(c['transaction_id'],c['vin'])).fetchone()
                    if found:registration=found[0]
                lab.add_case(db,batch,dict(vin=c['vin'],registration=registration,vehicle=c['vehicle'],
                    work_order_id=c['transaction_id'],work_order_code=c['document_code'],work_group=', '.join(c['operation_groups']),
                    customer_type='unknown',intake='',intake_source='',references={}))
        finally:
            if connection:connection.close()
    app=FastAPI()
    def require(request):
        if not request.client or request.client.host not in {'127.0.0.1','::1'}:raise HTTPException(403)
    install(app,root,require)
    uvicorn.run(app,host='127.0.0.1',port=args.port,log_level='warning')


if __name__=='__main__':main()
