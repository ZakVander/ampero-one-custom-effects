import ghidra.app.script.GhidraScript;
import ghidra.app.emulator.EmulatorHelper;
import ghidra.program.model.address.*;
import ghidra.program.model.listing.*;
import java.io.*; import java.math.BigInteger; import java.nio.file.*;

// Args: vectors, output, patch ("addr hex" lines), stages (2 or 4).
// Writes the patch (in memory only: use with -readOnly), disassembles
// each piece ("# addr instruction"; the state at 0x4B10 shows up as data)
// and emulates, for each "x acc1 .. accN held" line of the vectors:
// r12 = x, r3 = acc1, r2 = acc2, acc3 and acc4 at 0x4B10/0x4B14,
// r10 = 0x20004C7C with the held value at [r10,#2] and r0 = 1 (channel
// index), from 0x45AA to 0x4616. Checks that r0 is still 1 and writes
// "r1 r3 r2 [acc3 acc4]" (signed). Verification of
// arm_pedal.set_lowpass against pedal_lpf_model.step.
public class EmuPedal extends GhidraScript {
  static final long START = 0x45AAL, EXIT = 0x4616L, OUTS = 0x20004C7CL,
                    STATE = 0x4B10L;
  byte[] word(long v) {
    return new byte[]{(byte) v, (byte) (v >> 8), (byte) (v >> 16), (byte) (v >> 24)};
  }
  int read32(EmulatorHelper e, long a) {
    byte[] w = e.readMemory(toAddr(a), 4);
    return (w[0] & 0xFF) | (w[1] & 0xFF) << 8 | (w[2] & 0xFF) << 16 | (w[3] & 0xFF) << 24;
  }
  public void run() throws Exception {
    String[] a = getScriptArgs();
    int n = Integer.parseInt(a[3]);
    PrintWriter out = new PrintWriter(new FileWriter(a[1]));
    for (String l : Files.readAllLines(Paths.get(a[2]))) {
      if (l.isBlank()) continue;
      String[] p = l.trim().split(" ");
      long ad = Long.parseLong(p[0], 16);
      byte[] by = new byte[p[1].length() / 2];
      for (int i = 0; i < by.length; i++)
        by[i] = (byte) Integer.parseInt(p[1].substring(2 * i, 2 * i + 2), 16);
      clearListing(toAddr(ad), toAddr(ad + by.length - 1));
      setBytes(toAddr(ad), by);
      disassemble(toAddr(ad));
      for (Instruction i : currentProgram.getListing().getInstructions(
             new AddressSet(toAddr(ad), toAddr(ad + by.length - 1)), true))
        out.println("# " + i.getAddress() + "  " + i);
    }
    EmulatorHelper e = new EmulatorHelper(currentProgram);
    for (String l : Files.readAllLines(Paths.get(a[0]))) {
      if (l.isBlank()) continue;
      String[] p = l.trim().split(" ");
      e.writeRegister("r12", Long.parseLong(p[0]) & 0xFFFFFFFFL);
      e.writeRegister("r3", Long.parseLong(p[1]) & 0xFFFFFFFFL);
      e.writeRegister("r2", Long.parseLong(p[2]) & 0xFFFFFFFFL);
      if (n == 4) {
        e.writeMemory(toAddr(STATE), word(Long.parseLong(p[3])));
        e.writeMemory(toAddr(STATE + 4), word(Long.parseLong(p[4])));
      }
      e.writeRegister("r10", OUTS);
      int h = Integer.parseInt(p[n + 1]);
      e.writeMemory(toAddr(OUTS + 2), new byte[]{(byte) h, (byte) (h >> 8)});
      e.writeRegister("r0", 1);
      e.writeRegister("r1", 0xDEADBEEFL);
      e.setContextRegister(currentProgram.getRegister("TMode"), BigInteger.ONE);
      e.writeRegister(e.getPCRegister(), START);
      int k = 0;
      while (e.getExecutionAddress().getOffset() != EXIT) {
        if (++k > 80) throw new Exception("does not reach 0x4616: " + l);
        Address pc = e.getExecutionAddress();
        if (!e.step(monitor)) throw new Exception("error en " + pc + ": " + e.getLastError());
      }
      if (e.readRegister("r0").longValue() != 1)
        throw new Exception("r0 does not return 1: " + l);
      String s = (int) e.readRegister("r1").longValue() + " "
                 + (int) e.readRegister("r3").longValue() + " "
                 + (int) e.readRegister("r2").longValue();
      if (n == 4) s += " " + read32(e, STATE) + " " + read32(e, STATE + 4);
      out.println(s);
    }
    e.dispose(); out.close();
  }
}
