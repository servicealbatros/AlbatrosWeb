from finding_wording import wording, template_body, ADVISOR_NOTE


def test_parts_list_is_a_complete_professional_sentence_without_inventing_repairs():
    text=wording('PH22NFO','termostat si modul abs')
    assert 'sunt necesare termostatul și modulul ABS.' in text
    assert 'PH22NFO' in text
    assert 'înlocuire' not in text
    assert text.count('Bună ziua!')==1


def test_uncertainty_and_negative_diagnoses_are_preserved():
    for note in ['Posibil termostat defect; modulul abs necesită verificări.',
                 'Nu este necesar un termostat nou.']:
        text=wording('PH22NFO',note)
        assert 'sunt necesare termostatul' not in text
        assert note.replace('abs','ABS') in text


def test_single_part_and_plural_parts_have_matching_wording():
    assert 'este necesar termostatul.' in wording('B01TST','termostat')
    assert 'este necesară bateria.' in wording('B01TST','baterie')
    assert 'sunt necesare plăcuțele de frână față.' in wording('B01TST','placute fata')


def test_template_body_uses_outer_template_greeting_once():
    full=wording('PH22NFO','termostat si modul abs')
    body=template_body(full)
    assert not body.startswith('Bună ziua')
    assert 'Service Albatros' not in body
    assert 'sunt necesare termostatul și modulul ABS.' in body


def test_finding_template_has_one_registration_and_advisor_contact_not_confirmation():
    import json
    from pathlib import Path
    full=wording('PH22NFO','termostat si modul abs')
    assert full.count('PH22NFO')==1
    assert full.count(ADVISOR_NOTE)==1
    assert ADVISOR_NOTE not in template_body(full)
    template=json.loads(Path('finding_message_template.json').read_text(encoding='utf-8'))
    body=template['components'][0]['text']
    rendered=body.replace('{{1}}','Sorin').replace('{{2}}',template_body(full))
    assert rendered.count('PH22NFO')==1
    assert rendered.count(ADVISOR_NOTE)==1
    assert rendered.count('Bună ziua')==1
    assert 'confirmare' not in rendered
    assert '{{3}}' not in body
