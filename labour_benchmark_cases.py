"""Independent Romanian customer requests. Contains no guessed labour hours."""
GROUPS={
 'brake_pads_front':['Schimb plăcuțe față','Înlocuire plăcuțe frână față','Plăcuțele de pe puntea față'],
 'brake_pads_rear':['Schimb plăcuțe spate','Înlocuire plăcuțe frână spate','Plăcuțe la puntea spate'],
 'brake_discs_front':['Schimb discuri față','Înlocuire discuri frână față','Discurile de frână pe față'],
 'brake_discs_rear':['Schimb discuri spate','Înlocuire discuri frână spate','Discurile de frână pe spate'],
 'brake_caliper_rear':['Înlocuire etrier spate','Schimb etrier frână spate','Etrier stânga spate'],
 'timing_belt':['Schimb distribuție pe curea','Kit curea distribuție cu manoperă','Înlocuire curea de distribuție'],
 'engine_oil':['Schimb ulei motor','Înlocuire ulei motor','Doar uleiul de motor'],
 'oil_filter':['Schimb filtru ulei','Înlocuire filtru de ulei','Doar filtru ulei'],
 'air_filter':['Schimb filtru aer','Înlocuire filtru de aer','Doar filtrul de aer'],
 'cabin_filter':['Schimb filtru habitaclu','Înlocuire filtru polen','Filtru de praf și polen'],
 'fuel_filter':['Schimb filtru combustibil','Înlocuire filtru motorină','Doar filtru de carburant'],
 'spark_plugs':['Schimb bujii','Înlocuire bujii aprindere','Set bujii cu manoperă'],
 'glow_plugs':['Schimb bujii incandescente','Înlocuire bujii incandescente','Bujii incandescente cu manoperă'],
 'clutch':['Schimb ambreiaj','Înlocuire kit ambreiaj','Kit de ambreiaj cu manoperă'],
 'flywheel':['Schimb volantă','Înlocuire volantă cu masă dublă','Volanta motorului cu manoperă'],
 'shock_front':['Schimb amortizoare față','Înlocuire telescoape față','Amortizoare de pe puntea față'],
 'shock_rear':['Schimb amortizoare spate','Înlocuire telescoape spate','Amortizoare de pe puntea spate'],
 'wheel_bearing_front':['Rulment roată față','Înlocuire butuc față','Schimb rulment față'],
 'wheel_bearing_rear':['Rulment roată spate','Înlocuire butuc spate','Schimb rulment spate'],
 'alternator':['Schimb alternator','Înlocuire alternator','Alternator cu manoperă'],
 'starter':['Schimb electromotor','Înlocuire demaror','Electromotor cu manoperă'],
 'water_pump':['Schimb pompă apă','Înlocuire pompă de apă','Pompa lichidului de răcire'],
 'thermostat':['Schimb termostat','Înlocuire termostat','Termostat defect — vreau înlocuire'],
 'radiator':['Schimb radiator răcire','Înlocuire radiator apă','Radiator de răcire cu manoperă'],
 'ac_compressor':['Schimb compresor climă','Înlocuire compresor aer condiționat','Compresor AC cu manoperă'],
 'battery':['Schimb baterie','Înlocuire acumulator','Baterie nouă cu manoperă'],
 'drive_belt':['Schimb curea accesorii','Înlocuire curea auxiliară','Cureaua de accesorii cu manoperă'],
 'lower_arm_front':['Basculă stânga față','Înlocuire braț inferior față','Schimb braț suspensie față stânga'],
 'tie_rod':['Schimb capăt de bară','Înlocuire capete de bară','Cap de bară cu manoperă'],
 'axial_tie_rod':['Schimb bieletă axială','Înlocuire bară axială de direcție','Bieletă de direcție cu manoperă'],
 'ball_joint_front':['Schimb pivot față','Înlocuire pivoți față','Pivot de suspensie față'],
 'stabilizer_link_front':['Schimb bieletă stabilizatoare față','Bielete antiruliu față','Bieletă bară stabilizatoare față'],
 'wheel_alignment_front':['Geometrie roți față','Reglaj direcție față','Reglaj convergență față'],
 'coolant':['Schimb antigel','Înlocuire lichid de răcire','Antigel cu manoperă'],
 'brake_fluid':['Schimb lichid frână','Înlocuire lichid de frână','Lichidul de frână trebuie schimbat'],
 'brake_bleeding':['Aerisire frâne','Aerisirea frânelor','Aerisire sistem de frânare'],
 'brake_shoes_rear':['Schimb saboți spate','Înlocuire saboți frână spate','Ferodouri spate cu manoperă'],
 'brake_drums_rear':['Schimb tamburi spate','Înlocuire tamburi frână spate','Tamburii de frână spate'],
 'brake_caliper_front':['Schimb etrier față','Înlocuire etrier frână față','Etrier dreapta față'],
 'wheel_alignment_rear':['Geometrie spate','Reglaj convergență spate','Reglaj geometrie direcție spate'],
 'spring_front':['Schimb arc față','Înlocuire arcuri față','Arc suspensie față'],
 'spring_rear':['Schimb arc spate','Înlocuire arcuri spate','Arc suspensie spate'],
 'shock_mount_front':['Flanșă amortizor față','Schimb flanșe față','Suport amortizor față'],
 'shock_mount_rear':['Flanșă amortizor spate','Schimb flanșe spate','Suport amortizor spate'],
}
CASES=[dict(text=text,expected=[key]) for key,phrases in GROUPS.items() for text in phrases]
CASES += [
 dict(text='Curea distributie si pompa apa',expected=['timing_belt','water_pump']),
 dict(text='Schimb distributie',expected=['timing_unknown']),
 dict(text='Kit distributie complet',expected=['timing_unknown']),
 dict(text='Termostat si kit distributie',expected=['thermostat','timing_unknown']),
 dict(text='Termostat și antigel',expected=['thermostat','coolant']),
 dict(text='Discuri și plăcuțe față',expected=['brake_discs_front','brake_pads_front']),
 dict(text='Plăcuțe față și spate',expected=['brake_pads_front','brake_pads_rear']),
 dict(text='Discuri spate și plăcuțe față',expected=['brake_discs_rear','brake_pads_front']),
 dict(text='Saboți și tamburi spate',expected=['brake_shoes_rear','brake_drums_rear']),
 dict(text='Ambreiaj și volantă',expected=['clutch','flywheel']),
 dict(text='Ulei motor și filtru ulei',expected=['engine_oil','oil_filter']),
 dict(text='Curea accesorii și alternator',expected=['drive_belt','alternator']),
 dict(text='Ulei cutie de transfer',expected=['transfer_case_oil']),
 dict(text='Ulei diferențial față și spate',expected=['differential_oil_front','differential_oil_rear']),
]
CASES += [
 dict(text='Verificare termostat',expected=[]),
 dict(text='Diagnoza alternator',expected=[]),
 dict(text='Verificare distributie pe lant',expected=[]),
 dict(text='Fara bujii, doar baterie',expected=['battery']),
 dict(text='Nu vreau discuri, numai placute fata',expected=['brake_pads_front']),
 dict(text='Fara filtru habitaclu; filtru aer',expected=['air_filter']),
 dict(text='Bucsa bascula fata',expected=[]),
 dict(text='Flansa cardan',expected=[]),
 dict(text='Curea alternator',expected=['drive_belt']),
 dict(text='Senzor uzura placute fata',expected=[]),
 dict(text='Pompa combustibil',expected=[]),
 dict(text='Filtru de particule',expected=[]),
]


def benchmark():
    from technician_request_worker_v6_time_parse_fix import detect_operations
    rows=[]
    for case in CASES:
        got=sorted({r['id'] for r in detect_operations(case['text'])})
        rows.append(dict(**case,actual=got,passed=set(got)==set(case['expected'])))
    return dict(total=len(rows),passed=sum(r['passed'] for r in rows),failed=[r for r in rows if not r['passed']])
