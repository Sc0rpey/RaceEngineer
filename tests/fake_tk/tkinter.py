class TclError(Exception): pass
class _W:
    def __init__(self,*a,**k): self._n=0
    def pack(self,*a,**k): pass
    def bind(self,*a,**k): pass
    def config(self,**k):
        for key in k: assert key in ("text","fg","bg"), key
    configure=config
    def winfo_x(self): return 0
    def winfo_y(self): return 0
class Tk(_W):
    def title(self,*a): pass
    def overrideredirect(self,*a): pass
    def attributes(self,*a): pass
    def geometry(self,*a): pass
    def protocol(self,*a): pass
    def after(self,ms,fn): self.cb=fn
    def mainloop(self): pass
    def destroy(self): pass
    def configure(self,**k): pass
class Frame(_W): pass
class Label(_W): pass
class Button(_W): pass
class Canvas(_W):
    def __init__(self,*a,**k): self.i=0
    def _new(self,*a,**k):
        self.i+=1
        for x in a:
            assert isinstance(x,(int,float)), a
        return self.i
    create_line=create_rectangle=create_text=create_oval=_new
    def coords(self,item,*xy):
        assert len(xy)>=4 and len(xy)%2==0, xy
        for x in xy: assert isinstance(x,(int,float))
    def itemconfigure(self,item,**k): pass
    def delete(self,*a): pass

class Toplevel(Tk):
    def withdraw(self): pass
    def deiconify(self): pass
Tk.withdraw=lambda self: None
Tk.deiconify=lambda self: None
Tk.minsize=lambda self,*a: None
Tk.after_cancel=lambda self,*a: None
Tk.geometry=lambda self,*a: "1280x820+0+0"
_W.pack_propagate=lambda self,*a: None
_W.winfo_width=lambda self: 600
_W.winfo_height=lambda self: 240
_W.config=lambda self,**k: None
_W.configure=lambda self,**k: None
class Scrollbar(_W):
    def set(self,*a): pass
    def yview(self,*a): pass
class Listbox(_W):
    def __init__(self,*a,**k): self.items=[]; self.sel=()
    def delete(self,a,b=None): self.items=[]
    def insert(self,where,s): self.items.append(s)
    def selection_set(self,i): self.sel=(i,)
    def curselection(self): return self.sel
    def yview(self,*a): pass
class Text(_W):
    def __init__(self,*a,**k): self.buf=[]
    def insert(self,where,s,*tags): self.buf.append(s)
    def delete(self,*a): self.buf=[]
    def tag_configure(self,*a,**k): pass
class StringVar:
    def __init__(self,value=""): self.v=value
    def get(self): return self.v
    def set(self,v): self.v=v
class _Menu:
    def __init__(self): self.items=[]
    def delete(self,*a): self.items=[]
    def add_command(self,label,command): self.items.append((label,command))
class OptionMenu(_W):
    def __init__(self,master,var,*vals): self.m=_Menu()
    def __getitem__(self,k): return self.m
_old_canvas_init=Canvas.__init__
_W.pack_forget=lambda self: None
_W.cget=lambda self,k: "Demo Ring - Grand Prix | car 999"
Text.get=lambda self,a,b=None: "front anti-roll bar -2 clicks, rear wing +1"
Canvas.create_polygon=Canvas._new
Canvas.tag_raise=lambda self,*a: None
class Scale(_W):
    def __init__(self,*a,**k): self.v=0; self.cmd=k.get('command')
    def set(self,v): self.v=v
    def get(self): return self.v
_W.pack_configure=lambda self,**k: None
Tk.clipboard_clear=lambda self: None
Tk.clipboard_append=lambda self,t: None
_W.winfo_vrootwidth=lambda self: 2560
_W.winfo_vrootheight=lambda self: 1440
_W.winfo_vrootx=lambda self: 0
_W.winfo_vrooty=lambda self: 0
class Entry(_W):
    def __init__(self,*a,**k): self.t=""
    def insert(self,i,s): self.t+=s
    def get(self): return self.t
    def delete(self,*a): self.t=""
_W.grid=lambda self,**k: None
_W.destroy=lambda self: None
_W.winfo_children=lambda self: []
import types as _t
filedialog=_t.SimpleNamespace(asksaveasfilename=lambda **k: _SAVE[0], askopenfilename=lambda **k: _OPEN[0])
messagebox=_t.SimpleNamespace(showinfo=lambda *a: _MSG.append(a[1]), showerror=lambda *a: _MSG.append("ERR "+a[1]))
_SAVE=[None]; _OPEN=[None]; _MSG=[]
