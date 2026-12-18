import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.*;
import ghidra.program.model.address.*;
import ghidra.program.model.symbol.*;
public class Refs extends GhidraScript {
  public void run() throws Exception {
    for (String s : getScriptArgs()) {
      long v = Long.parseLong(s,16);
      Address t = toAddr(v);
      println("== " + t);
      for (Reference r : getReferencesTo(t)) {
        Function f = getFunctionContaining(r.getFromAddress());
        println("  ref from " + r.getFromAddress() + " " + r.getReferenceType() + " in " + (f==null?"?":f.getName()+"@"+f.getEntryPoint()));
      }
      byte[] pat = {(byte)v,(byte)(v>>8),(byte)(v>>16),(byte)(v>>24)};
      Address a = currentProgram.getMinAddress();
      while ((a = currentProgram.getMemory().findBytes(a, pat, null, true, monitor)) != null) {
        Function f = getFunctionContaining(a);
        println("  literal at " + a + " in " + (f==null?"?":f.getName()+"@"+f.getEntryPoint()));
        a = a.add(1);
      }
    }
  }
}
