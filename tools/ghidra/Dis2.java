import ghidra.app.script.GhidraScript;
import ghidra.program.model.listing.*;
import ghidra.program.model.address.*;
public class Dis2 extends GhidraScript {
  public void run() throws Exception {
    String[] a=getScriptArgs();
    Address s=toAddr(Long.parseLong(a[0],16)), e=toAddr(Long.parseLong(a[1],16));
    disassemble(s);
    Instruction i=getInstructionAt(s);
    while(i!=null && i.getAddress().compareTo(e)<0){ println(i.getAddress()+"  "+i); Instruction n=i.getNext(); if(n==null){disassemble(i.getMaxAddress().add(1)); n=i.getNext();} i=n; }
  }
}
