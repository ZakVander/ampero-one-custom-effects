import ghidra.app.script.GhidraScript;
import ghidra.app.emulator.EmulatorHelper;
import ghidra.program.model.address.*;
import ghidra.program.model.lang.Register;
import ghidra.program.model.listing.*;
import ghidra.pcode.emulate.BreakCallBack;
import ghidra.pcode.pcoderaw.PcodeOpRaw;
import java.io.*; import java.math.BigInteger; import java.nio.file.*;

// Verification of arm_slots / build_firmware: applies a patch in memory
// (an "address hex" file per line; "-" = no patch) and emulates, for FX1
// (type 0) and FX2 (type 1), every algorithm: effect name
// (FUN_00015a68, algorithm < 86), and per parameter: name (GetParaName),
// default value (FUN_00016790), maximum (GetParaMaxVal), value text
// for 0 and 1 (FUN_00017770) and links (FUN_0001B3F8). Compare the output
// with the original firmware's: only the custom slots should change.
// Usage (with -readOnly): analyzeHeadless work/arm-ghidra ampero_arm -process
//   -noanalysis -readOnly -scriptPath tools/ghidra -postScript
//   EmuSlots.java output.txt patch.txt
public class EmuSlots extends GhidraScript {
  static final long RET = 0x00FFFF00L;
  long call(EmulatorHelper e, long fn, long a0, long a1, long a2) throws Exception { return call4(e,fn,a0,a1,a2,0); }
  long call4(EmulatorHelper e, long fn, long a0, long a1, long a2, long a3) throws Exception { e.writeRegister("r3", a3);
    e.writeRegister("r0", a0); e.writeRegister("r1", a1); e.writeRegister("r2", a2);
    e.writeRegister("sp", 0x20030000L); e.writeRegister("lr", RET | 1);
    e.setContextRegister(currentProgram.getRegister("TMode"), BigInteger.ONE);
    e.writeRegister(e.getPCRegister(), fn);
    for (int k = 0; k < 20000; k++) {
      if (e.getExecutionAddress().getOffset() == RET) return e.readRegister("r0").longValue();
      // "bx Rm", "pop {..., pc}", "tbb/tbh" and "bl" by hand: Ghidra's ARM
      // modifier fails when switching modes inside step(); here all the
      // code is Thumb.
      Address pc = e.getExecutionAddress();
      Instruction ins = getInstructionAt(pc);
      if (ins != null && ins.getMnemonicString().equals("bx")) {
        long t = e.readRegister(ins.getRegister(0)).longValue();
        e.writeRegister(e.getPCRegister(), t & ~1L); continue; }
      if (ins != null && ins.getMnemonicString().startsWith("pop")
          && ins.toString().contains("pc")) {
        String regs = ins.toString().replaceAll(".*\\{|\\}.*", "");
        long sp = e.readRegister("sp").longValue();
        long target = 0;
        for (String r : regs.split(",")) {
          byte[] w = e.readMemory(toAddr(sp), 4);
          long v = (w[0] & 0xFFL) | (w[1] & 0xFFL) << 8 | (w[2] & 0xFFL) << 16 | (w[3] & 0xFFL) << 24;
          sp += 4;
          if (r.trim().equals("pc")) target = v; else e.writeRegister(r.trim(), v);
        }
        e.writeRegister("sp", sp);
        e.writeRegister(e.getPCRegister(), target & ~1L); continue; }
      if (ins != null && (ins.getMnemonicString().equals("tbb")
          || ins.getMnemonicString().equals("tbh"))) {
        Object[] ops = ins.getOpObjects(0);
        String rn = ops[0].toString(), rm = ops[1].toString();
        long base = rn.equals("pc") ? pc.getOffset() + 4 : e.readRegister(rn).longValue();
        long idx = e.readRegister(rm).longValue();
        boolean h = ins.getMnemonicString().equals("tbh");
        byte[] w = e.readMemory(toAddr(base + (h ? 2 * idx : idx)), h ? 2 : 1);
        long off = (w[0] & 0xFFL) | (h ? (w[1] & 0xFFL) << 8 : 0);
        e.writeRegister(e.getPCRegister(), pc.getOffset() + 4 + 2 * off); continue; }
      if (ins != null && ins.getMnemonicString().equals("bl")) {
        e.writeRegister("lr", (pc.getOffset() + ins.getLength()) | 1L);
        e.writeRegister(e.getPCRegister(), ins.getFlows()[0].getOffset()); continue; }
      if (!e.step(monitor)) throw new Exception("error en " + pc + ": " + e.getLastError());
    }
    throw new Exception("does not return: " + a0 + " " + a1 + " " + a2);
  }
  String str(EmulatorHelper e, long a) {
    if (a == 0) return "<0>";
    StringBuilder s = new StringBuilder();
    for (long k = a; k < a + 64; k++) {
      byte b = e.readMemoryByte(toAddr(k)); if (b == 0) break; s.append((char) b); }
    return s.toString();
  }
  public void run() throws Exception {
    String[] a = getScriptArgs();
    PrintWriter out = new PrintWriter(new FileWriter(a[0]));
    if (!a[1].equals("-")) {
      for (String l : Files.readAllLines(Paths.get(a[1]))) {
        if (l.isBlank()) continue;
        String[] p = l.trim().split(" ");
        long ad = Long.parseLong(p[0], 16); byte[] by = new byte[p[1].length() / 2];
        for (int i = 0; i < by.length; i++) by[i] = (byte) Integer.parseInt(p[1].substring(2*i, 2*i+2), 16);
        clearListing(toAddr(ad), toAddr(ad + by.length - 1));
        setBytes(toAddr(ad), by);
      }
      for (String l : Files.readAllLines(Paths.get(a[1]))) { if (l.isBlank()) continue; long ad = Long.parseLong(l.trim().split(" ")[0], 16); if (ad < 0x80000000L && (ad & 1) == 0) disassemble(toAddr(ad)); }
      for (int k = 2; k < a.length; k++) {
        long s = Long.parseLong(a[k], 16);
        disassemble(toAddr(s));
        for (Instruction i : currentProgram.getListing().getInstructions(
               new AddressSet(toAddr(s), toAddr(s + 23)), true)) out.println("# " + i.getAddress() + "  " + i);
      }
      for (Instruction i : currentProgram.getListing().getInstructions(
             new AddressSet(toAddr(0x17668L), toAddr(0x1767bL)), true)) out.println("# " + i.getAddress() + "  " + i);
      for (Instruction i : currentProgram.getListing().getInstructions(
             new AddressSet(toAddr(0x176f8L), toAddr(0x176ffL)), true)) out.println("# " + i.getAddress() + "  " + i);
    }
    EmulatorHelper e = new EmulatorHelper(currentProgram);
    // All the code is Thumb: the mode switch of "bx" does nothing
    // (avoids the "emulator is not STOPPED" error of the ARM modifier).
    for (String op : new String[]{"setISAMode", "SetThumbMode", "setThumbMode"})
      try { e.registerCallOtherCallback(op, new BreakCallBack() {
              public boolean pcodeCallback(PcodeOpRaw o) { return true; } });
            out.println("# callother " + op); } catch (Exception x) { }
    long tab = getInt(toAddr(0x17638L)) & 0xFFFFFFFFL;
    for (int t = 0; t <= 1; t++) {
      int na = getShort(toAddr(tab + 2 * t)) & 0xFFFF;
      for (int alg = 0; alg < na; alg++) {
        if (t <= 1 && alg < 86) out.println("E " + t + " " + alg + " " + str(e, call(e, 0x15a68L, t, alg, 0)));
        long np = call(e, 0x18954L, t, alg, 0);
        for (int p = 0; p < np; p++)
          out.println(t + " " + alg + " " + p + " " + str(e, call(e, 0x1758cL, t, alg, p))
                      + " | " + call(e, 0x16790L, t, alg, p) + " " + call(e, 0x168ccL, t, alg, p) + " | " + str(e, call4(e, 0x17770L, t, alg, p, 0)) + " / " + str(e, call4(e, 0x17770L, t, alg, p, 1)));
        // Linked parameters (FUN_0001B3F8, SyncTab.c): "S type alg
        // parameter->linked ...". There are only tables for types 0, 1, 6 and 7.
        if (t == 0 || t == 1 || t == 6 || t == 7) {
          long buf = 0x20020000L;
          long nl = call(e, 0x1b3f8L, t, alg, buf);
          StringBuilder sb = new StringBuilder("S " + t + " " + alg + ":");
          for (int k = 0; k < nl; k++) {
            byte[] w = e.readMemory(toAddr(buf + 6 * k), 4);
            sb.append(" ").append((w[0] & 0xFF) | (w[1] & 0xFF) << 8).append("->")
              .append((w[2] & 0xFF) | (w[3] & 0xFF) << 8);
          }
          out.println(sb);
        }
      }
    }
    e.dispose(); out.close();
  }
}
