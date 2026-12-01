import com.example.lms.assist.NovaFocusTurnAssembler;

/** Pure admission prerequisite, not a provider-call or CAMERA state integration test. */
public final class CrossSurfaceUtteranceProbe {
    private static int checks;
    private static void check(boolean condition, String name) {
        if (!condition) throw new AssertionError(name);
        checks++;
        System.out.println("PASS " + name);
    }
    public static void main(String[] args) {
        var turn = new NovaFocusTurnAssembler();
        turn.update("speech-1", "still speaking", false, 100);
        check(!turn.finalReady(60_000, 3_000), "interim-never-ready-even-after-long-silence");
        turn.update("speech-1", "confirmed question", true, 1_000);
        check(!turn.finalReady(3_999, 3_000), "asr-final-still-waits-full-quiet-window");
        check(turn.finalReady(4_000, 3_000), "quiet-window-boundary-admits-final");
        turn.update("speech-2", "followup still speaking", false, 4_100);
        check(!turn.finalReady(20_000, 3_000), "followup-interim-blocks-admission");
        turn.update("speech-2", "confirmed followup", true, 4_200);
        check(turn.finalReady(7_200, 3_000)
                && turn.text().equals("confirmed question confirmed followup"),
                "followup-context-survives-until-all-parts-final");
        turn.clear();
        check(!turn.hasInput() && !turn.finalReady(99_999, 3_000), "clear-cannot-resurrect-previous-answer");
        System.out.println("checks=" + checks);
    }
}
