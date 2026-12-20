"""Optional fixed-layout cross-check. Read only the numeric glyph bank, never ZIP code."""
from io import BytesIO
from hashlib import sha256
from zipfile import ZipFile


class TableReader:
    def __init__(self, packet, bank_sha):
        import numpy as np
        with ZipFile(BytesIO(packet)) as z:
            g = z.read("glyph3.npz")
        if sha256(g).hexdigest()!=bank_sha:
            raise ValueError("glyph_bank_drift")
        with np.load(BytesIO(g),allow_pickle=False) as lib:
            self.bank = {k:lib[k] for k in ("d","dl","s","sl")}

    def glyph(self, patch, key, limit):
        import numpy as np
        labels = self.bank[key+"l"]
        scores=np.min([np.mean(self.bank[key]!=np.roll(patch,(i,j),(0,1)),axis=(1,2))
                       for i in (-1,0,1) for j in (-1,0,1)],axis=0)
        idx=int(scores.argmin())
        return str(labels[idx]) if (scores[idx]<=limit and
            scores[labels!=labels[idx]].min()-scores[idx]>=.022) else "?"

    def read(self, jpg):
        import numpy as np
        from PIL import Image
        with Image.open(BytesIO(jpg)) as im:
            if im.size != (1500,888):
                return {}
            a=np.array(im.convert("L"))
        # Only for the opt-in reference layout. Never transfer coordinates by default.
        result={}
        for seat,y,xs in (("N",172,[698]),("S",584,[698]),
                          ("E",398,[1172,1187,1204,1236,1268]),
                          ("W",398,[161,193,210,225,237,269])):
            values=set()
            for x in xs:
                if (a[y-1,x+10:x+80].mean()>=160 or a[y,x+10:x+80].mean()<=200 or
                        (a[y+5:y+36,x-1]<110).sum()<=15):
                    continue
                p=a[y:y+43,x:x+18]<168
                values.add(self.glyph(p[2:25],"d",.077)+self.glyph(p[25:43],"s",.08))
            result[seat]=sorted(values)
        return result
