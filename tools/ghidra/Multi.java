import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.*;
import ghidra.util.task.ConsoleTaskMonitor;
import java.io.*;
public class Multi extends GhidraScript {
  public void run() throws Exception {
    String[] a = getScriptArgs();
    PrintWriter out = new PrintWriter(new FileWriter(a[0]));
    DecompInterface d = new DecompInterface(); d.openProgram(currentProgram);
    for (int k=1;k<a.length;k++){
      Function f=getFunctionAt(toAddr(Long.parseLong(a[k],16)));
      if(f==null){out.println("// no function at "+a[k]);continue;}
      out.println("//==== "+f.getName()+" @ "+f.getEntryPoint()+"  callers: "+f.getCallingFunctions(monitor));
      DecompileResults r=d.decompileFunction(f,120,new ConsoleTaskMonitor());
      if(r.decompileCompleted()) out.println(r.getDecompiledFunction().getC());
    }
    out.close();
  }
}
