"""Stable source IDs, including disc-only references for technical lab dialogue."""
import hashlib

# The dialogue keys and the original media identify these lines for rebuilds.
# Translation work files retain the story cue instead of the test parameters.
DISC_REFERENCES={
    'a628384211fc':'[SC3 source a628384211fc] The readings fluctuated before stabilizing.',
    '2183262bf294':'[SC3 source 2183262bf294] Within expectations. What about the final phase?',
    '3d6a84cd30de':'[SC3 source 3d6a84cd30de] The final reading returned to normal.',
    '3e8b744470cf':'[SC3 source 3e8b744470cf] Exactly as expected.',
    '5501a55e2c5c':'[SC3 source 5501a55e2c5c] The report indicates a lingering danger.',
}

def source_id(text):
    if text.startswith('[SC3 source '):
        key=text[12:24]
        if DISC_REFERENCES.get(key)==text:return key
    return hashlib.sha1(text.encode('utf-8')).hexdigest()[:12]

def source_reference(text):
    return DISC_REFERENCES.get(source_id(text),text)
