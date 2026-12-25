# Extragere tehnică TecRMI prin AutoTotal

Implementare locală, separată de ofertarea comercială. Nu este activată în
Dashboard sau publicată în producție.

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
