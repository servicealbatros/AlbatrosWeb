"""Public progress for the two advisor searches; never equate parts with labour success."""
RUNNING={'queued','running','identifying','standby','waiting','pending'}
READY={'ready','complete','completed'}
LABELS={'ready':'Finalizat','complete':'Finalizat','completed':'Finalizat','running':'În lucru','queued':'În așteptare',
        'identifying':'Identifică mașina','standby':'În rezervă','partial':'Rezultat parțial','needs_verification':'De verificat',
        'needs_vehicle_data':'Date vehicul de confirmat','error':'Eroare','failed':'Eroare','unavailable':'Indisponibil',
        'not_started':'Nepornit','interrupted':'Întrerupt'}


def build(parts,labour,mode='parts_and_labour'):
    def source(name,data):
        state=str(data.get('status') or 'not_started').lower()
        return dict(name=name,status=state,label=LABELS.get(state,'De verificat'),message=str(data.get('message') or '')[:600])
    rows=[] if mode=='labour_only' else [source('Piese',parts)]
    rows.append(source('Manoperă',labour))
    running=any(r['status'] in RUNNING for r in rows)
    ready=all(r['status'] in READY for r in rows)
    started=any(r['status']!='not_started' for r in rows)
    status='running' if running else 'ready' if ready else 'needs_verification' if started else 'not_started'
    message=('Căutarea este în curs. Poți continua să editezi oferta.' if running else
             'Căutarea s-a încheiat. Rezultatele sunt pregătite pentru verificare.' if ready else
             'Căutarea s-a încheiat cu informații lipsă sau erori. Verifică detaliile de mai jos.' if started else
             'Alege ce dorești să ofertezi.')
    return dict(ok=True,status=status,finished=bool(started and not running),message=message,sources=rows,
                missing_operations=[str(r.get('canonical') or r.get('id') or '')[:160]
                                    for r in labour.get('unresolved_operations') or [] if isinstance(r,dict)],
                labour_sources=[source('Haynes · Inter Cars',labour.get('haynes_result') or {}),
                                source('TecRMI · AutoTotal',labour.get('tecrmi_result') or {})])
