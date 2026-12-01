"""Decode the compact metadata dictionary and verify each real prior-admission observation."""
import json
from pathlib import Path
import re
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from verify_merge_historical_admission import END,FIELDS,frame_or_legacy,verify

HEADER=('<|im_start|>system\nCheck evidence, authority and prerequisites. Letter only.<|im_end|>\n<|im_start|>user\n'
        'F2 S=kind,scope,root,unit,known,valid_from,valid_until; [prefix]=prefix+scope\n')
DICTIONARY=('kind','scope','root','unit','known','valid_from','valid_until')


def unescape(raw):
    text=raw.decode()
    assert not re.search(r'~(?!~|[0-9a-f]+;)',re.sub(r'~~','',text))
    return re.sub(r'~~|~[0-9a-f]+;',lambda m:'~' if m[0]=='~~' else chr(int(m[0][1:-1],16)),text)


def parse(prompt,doc,q,options):
    if not prompt.startswith(HEADER):return frame_or_legacy(prompt,doc,q,options)
    assert prompt.endswith(END)
    data=prompt[len(HEADER):-len(END)].encode()
    record={}
    if data[:1] in (b'S',b'M'):
        meta,data=data.split(b'\n',1);values=json.loads(unescape(meta[1:]))
        if meta.startswith(b'S'):
            assert isinstance(values,list) and len(values)==7
            record=dict(zip(DICTIONARY,values))
            if isinstance(record['root'],list):
                [pre]=record['root'];assert isinstance(pre,str) and isinstance(record['scope'],str) and record['scope']
                record['root']=pre+record['scope']
        else:record=values
        assert isinstance(record,dict) and 'text' not in record
        marker=b'T'
    else:marker=b'R'
    frame=re.match(marker+rb'(0|[1-9][0-9]*):',data);assert frame
    last=frame.end()+int(frame[1]);assert data[last:last+1]==b'\n'
    contents=unescape(data[frame.end():last])
    if marker==b'T':record['text']=contents
    else:record=json.loads(contents)
    assert record=={k:doc[k] for k in FIELDS}
    remaining=data[last+1:].split(b'\n');assert remaining.pop()==b'' and len(remaining)==4
    for x,tag,value in zip(remaining,b'QABC',[q,*options]):
        assert x[:2]==bytes([tag])+b' ' and unescape(x[2:])==value
    return 'framed_dictionary'


if __name__=='__main__':print(verify(sys.argv[1],parse))
