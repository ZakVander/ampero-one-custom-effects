import ghidra.app.script.GhidraScript;
import ghidra.app.decompiler.*;
import ghidra.program.model.listing.*;
import ghidra.util.task.ConsoleTaskMonitor;
import java.util.*;
import java.io.*;
public class Tree2 extends GhidraScript {
  public void run() throws Exception {
    String[] a = getScriptArgs();
    println("functions total: "+currentProgram.getFunctionManager().getFunctionCount());
    PrintWriter out = new PrintWriter(new FileWriter(a[2]));
    DecompInterface d = new DecompInterface(); d.openProgram(currentProgram);
    Set<Function> seen = new LinkedHashSet<>(); Deque<Object[]> q = new ArrayDeque<>();
    ghidra.program.model.address.Address st=toAddr(Long.parseLong(a[0],16)); if(getFunctionAt(st)==null){disassemble(st); createFunction(st,null);} analyzeChanges(currentProgram); q.add(new Object[]{getFunctionAt(st),0});
    int depth=Integer.parseInt(a[1]);
    while(!q.isEmpty()){
      Object[] e=q.poll(); Function f=(Function)e[0]; int dd=(Integer)e[1];
      if(f==null||seen.contains(f)) continue; seen.add(f);
      DecompileResults r=d.decompileFunction(f,60,new ConsoleTaskMonitor());
      out.println("//==== "+f.getName()+" @ "+f.getEntryPoint()+" depth "+dd);
      if(r.decompileCompleted()) out.println(r.getDecompiledFunction().getC());
      if(dd<depth) for(Function c: f.getCalledFunctions(monitor)) q.add(new Object[]{c,dd+1});
    }
    out.close();
  }
}
