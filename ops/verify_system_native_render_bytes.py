"""Independently recover the actual Qwen byte stream from GGUF BPE vocabulary entries and token IDs."""
from pathlib import Path


SIZES={0:1,1:1,2:2,3:2,4:4,5:4,6:4,7:1,10:8,11:8,12:8}


def integer(file,count):
    data=file.read(count)
    if len(data)!=count:raise ValueError('Incomplete GGUF integer')
    return int.from_bytes(data,'little')


def string(file):
    n=integer(file,8);data=file.read(n)
    if len(data)!=n:raise ValueError('Incomplete GGUF string')
    return data.decode()


def skip(file,kind,n=1):
    if kind in SIZES:file.seek(SIZES[kind]*n,1)
    elif kind==8:
        for _ in range(n):file.seek(integer(file,8),1)
    elif kind==9:
        for _ in range(n):skip(file,integer(file,4),integer(file,8))
    else:raise ValueError('Unsupported GGUF metadata kind')


def vocabulary(model):
    with Path(model).open('rb') as file:
        assert file.read(4)==b'GGUF' and integer(file,4)==3
        integer(file,8);fields=integer(file,8);tokenizer=tokens=None
        for _ in range(fields):
            name=string(file);kind=integer(file,4)
            if name=='tokenizer.ggml.model':
                assert kind==8;tokenizer=string(file)
            elif name=='tokenizer.ggml.tokens':
                assert kind==9 and integer(file,4)==8
                tokens=[string(file) for _ in range(integer(file,8))]
            else:skip(file,kind)
            if tokenizer and tokens:break
    assert tokenizer=='gpt2' and len(tokens)>150000
    printable=[*range(33,127),*range(161,173),*range(174,256)]
    char_to_byte={chr(i):i for i in printable}
    hidden=[i for i in range(256) if i not in printable]
    char_to_byte.update({chr(256+n):b for n,b in enumerate(hidden)})
    return tokens,char_to_byte


def decode(tokens,vocab):
    words,mapping=vocab
    assert all(type(i) is int and 0<=i<len(words) for i in tokens)
    return bytes(mapping[c] for i in tokens for c in words[i])
