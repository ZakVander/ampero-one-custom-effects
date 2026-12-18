import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.*;
import ghidra.program.model.address.*;
import ghidra.util.task.ConsoleTaskMonitor;
import java.io.*;
public class DumpAt extends GhidraScript {
  public void run() throws Exception {
    String[] a = getScriptArgs();
    PrintWriter out = new PrintWriter(new FileWriter(a[0]));
    DecompInterface d = new DecompInterface(); d.openProgram(currentProgram);
    byte[] pat = {0x3d,0x46,0x52,0x4d,0x57};
    Address s = currentProgram.getMinAddress();
    while(true){
      Address h = currentProgram.getMemory().findBytes(s, pat, null, true, monitor);
      if(h==null) break;
      Function f = getFunctionContaining(h);
      out.println("//#### hit "+h+" in "+(f==null?"none":f.getName()+" @ "+f.getEntryPoint()));
      if(f!=null){
        out.println("// callers: "+f.getCallingFunctions(monitor));
        DecompileResults r=d.decompileFunction(f,120,new ConsoleTaskMonitor());
        if(r.decompileCompleted()) out.println(r.getDecompiledFunction().getC());
      }
      s = h.add(1);
    }
    out.close();
  }
}
