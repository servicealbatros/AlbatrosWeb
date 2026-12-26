"""Native component names require their assembly context, not invoice codes."""
import re
from tecrmi_technical_catalogue import text
from quote_test_scope import family

def words(value):
    # Native VAG descriptions preserve a printed line break as ``din- tata``.
    value=re.sub(r'\bdin-\s+tata\b','dintata',str(value or ''),flags=re.I)
    return re.sub(r'\bcureaua\b','curea',text(value))

def contextual_match(target,name,context,detail):
    """Generic names are accepted only in the independently scoped assembly.

    These are catalogue references for review, not confirmed replacement kits.
    No part numbers or quantities are inferred from the component name.
    """
    label=words(name);ctx=words(context+' '+str(target.get('native_category_path') or ''))
    if any(words(t) in label for t in target.get('terms') or () if words(t)):return True
    ident=family(target.get('requested_item'))
    if ident=='transmission_filter' and re.search(r'cutie|transmission|gearbox|ambreiaj dublu',ctx):
        return label in {'cartus de filtru','cartus filtrant','filter element','filter insert','hydraulic filter'}
    if ident=='timing_chain' and re.search(r'timing|distribut|valve train',ctx):
        return label in {'chain','sprocket','camshaft sprocket','crankshaft sprocket'}
    if ident=='stabilizer_link_front' and re.search(r'antiruliu|stabili|tren fata|front axle',ctx):
        # A manufacturer's explicit supersession can clarify an ambiguous old
        # title. A bare anti-roll bar, without that evidence, is not a link.
        replacement=' '.join(str(a.get('value') or '') for a in detail.get('attributes') or [] if a.get('key')=='replacement')
        return bool(re.search(r'\bbieleta\b|\bstabilizer link\b|\bstabiliser link\b',words(replacement)))
    return False
