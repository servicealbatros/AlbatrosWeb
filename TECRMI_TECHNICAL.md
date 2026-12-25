# Extragere tehnică TecRMI prin AutoTotal

Implementare locală, separată de ofertarea comercială. Nu este activată în
Dashboard sau publicată în producție.

Interfața separată de comparații este descrisă în [QUOTE_TEST_LAB.md](QUOTE_TEST_LAB.md).

## Acoperire

`tecrmi_technical_catalogue.catalogue()` parcurge întregul arbore furnizat pentru
tipul exact de vehicul. Nu folosește lista fixă `OPERATION_LIBRARY`. Reviziile,
filtrele, distribuția, frânarea, suspensia, direcția, transmisia, motorul, răcirea,
alimentarea, evacuarea și orice alte operații prezente în arbore pot fi listate
și selectate prin identificatorii lor din sursă. Aceasta nu garantează că fiecare
operație există pentru orice vehicul sau abonament.

## Citire

`read_technical(request_id, identity_file, expected_vin, query='', reference=None)`
reutilizează identificarea verificată și sesiunea AutoTotal. Fără `reference`
returnează catalogul/candidații. Cu referința exactă returnată de catalog citește
detaliile operației. Arborele este recitit pentru a respinge referințe dispărute
sau aparținând altui tip de vehicul.

Se folosesc numai citirile deja cunoscute ale aplicației AutoTotal:
`/car/repair/getRepair` și `/car/repair/getRepairTime`. Nu se presupune existența
unor rute AutoTotal echivalente cu API-ul direct TecRMI.

Workerul existent acceptă suplimentar `--technical-only`. Rezultatul este salvat
într-un fișier separat, cu sufixul `_technical.json`; identificarea are fișierul
ei separat. `--operation-ref=...` primește exact referința returnată la listare.
Acest mod nu trece rezultatul prin calculul tarifului, al adaosului de timp sau
al rezervei de programare și nu modifică rezultatul comercial existent.

## Interpretarea rezultatului

- Orele rămân cele din sursă. Timpii invalizi sau unitățile necunoscute sunt
  marcate pentru verificare.
- Variantele sunt păstrate separat. Nu se selectează automat timpul maxim.
- Suboperațiile incluse și suplimentele rămân separate de timpul principal.
- Piesele, consumabilele și pașii de reparație sunt păstrați numai dacă sunt
  publicați explicit în câmpurile suportate ale răspunsului. Valorile rămân date
  din sursă, fără cantități, coduri sau compatibilități inventate.
- `not_exposed` cu `items: null` înseamnă informație indisponibilă, nu o listă
  confirmată goală. O listă explicită goală este diferențiată.
- Pozițiile de manoperă nu sunt convertite în instrucțiuni de demontare/montare.

**Limitare rămasă:** nu s-a verificat live dacă răspunsul AutoTotal conține
listele de piese și manualele. Câmpurile alternative sunt testate cu fixture-uri
sintetice. Dacă aceste informații sunt expuse prin servicii separate, adaptorul
lor necesită confirmarea rutei și accesului autorizat; nu este implementat prin
ghicirea unui endpoint `PartsForWorks` sau `Manuals` în AutoTotal.

## Teste

`python -m unittest test_tecrmi_technical_catalogue.py test_labour_independent.py test_labour_accuracy.py`

Testele folosesc catalog și identitate sintetice, transport mock și directoare
temporare. Verifică 17 categorii/denumiri de exemplu, operații noi în afara
vocabularului fix, identități greșite, referințe expirate, variante multiple,
ore/unități invalide și păstrarea ieșirii comerciale. Nu interoghează furnizorii
reali și nu trimit mesaje sau scriu în DSM.

## Comparația cu 20 de devize reale

Utilizatorul a ales explicit **devize finale închise/facturate**, pentru clienți
persoane fizice, cu VIN verificat și lucrări mecanice diferite. O ofertă inițială
nu este interschimbabilă cu devizul final: acesta poate include suplimente.

`technical_benchmark_cli.py` citește copia locală DSM cu SQLite `mode=ro` și
pregătește candidați diverși. Clasificarea lucrărilor după denumire este folosită
numai la eșantionare, nu reprezintă un rezultat normativ TecRMI. Candidații nu
sunt considerați persoane fizice după nume sau lipsa CUI-ului. Lotul eligibil
este selectat separat, numai cu dovezi explicite pentru tipul clientului.

Exemplu PowerShell, cu directoare de test proprii:

```powershell
python technical_benchmark_cli.py --database 'C:\cale\dsm_history.sqlite3' --output 'C:\cale\benchmark-test'
```

Rezultă:

- `cases.private.json`: devizele de referință, VIN-urile și liniile necesare
  comparației; fără nume, telefoane sau prețuri;
- `catalogue-inputs.private.json`: vehiculul și descrierea lucrărilor, fără
  coloanele de coduri, cantități și ore istorice ale consilierului;
- `comparison-status.json`: blocajele individuale și numărul real comparabil;
- `report.md`: raport fără VIN-uri și date de contact, cu starea preselecției.

Nu încărca fișierele private în Git sau în rapoarte publice. Pregătirea nu face
interogări către catalog, nu pornește importuri și nu modifică producția.

`technical_benchmark.compare(case, source)` compară numai rezultate independente
pe același VIN și document. Rezultatul normalizat al catalogului trebuie să aibă:

- `vin`, `transaction_id`, `status` (`ready` sau `needs_verification`);
- `source_evidence`: `provider='TecRMI via AutoTotal'`, `captured_at`,
  `operation_references`, `vehicle_identity_verified=True`, plus dovezi separate
  `parts_reference` și `hours_reference` pentru secțiunile respective;
- `required_parts`: cod, producător, cantitate și unitate, numai dintr-o sursă
  independentă confirmată; `None` dacă nu sunt expuse;
- `technical_hours`: timp normat pentru conținutul exact al lucrării;
- `scope_confirmed=True` numai după validarea operațiilor și a includerilor,
  fără dublarea timpilor operațiilor incluse.

Acesta este un contract al comparației locale, **nu schema răspunsului AutoTotal**.
Listele brute ale cititorului tehnic nu pot fi copiate automat în acest contract
fără identificarea câmpurilor reale, a aplicabilității și a unităților.

Codurile păstrează zerourile inițiale; producătorul și unitățile trebuie să
corespundă. Codurile alternative, mărcile diferite și piesele suplimentare rămân
de verificat până există dovadă de echivalență/aplicabilitate. Orele sunt
comparate numai pentru același conținut și unități orare. O diferență nu este
declarată automat greșeală a consilierului.

La pregătirea din 25 decembrie 2026 au fost găsiți 20 de candidați reali pentru
16 familii de lucrări în copia importată la **12 octombrie 2026**. Copia nu
păstrează tipul clientului pentru niciun document; prin urmare **0 cazuri sunt
eligibile PF confirmate și 0/20 comparații reale sunt executate**. Cititorul de
test nu are o conexiune locală disponibilă la sesiunea de catalog. Piesele și
instrucțiunile din răspunsuri reale AutoTotal rămân de validat separat.

Verificări locale ale mecanismului (fixture-uri sintetice, distincte de cele 20
de comparații reale):

```powershell
python -m unittest test_technical_benchmark.py test_technical_benchmark_cli.py
```
