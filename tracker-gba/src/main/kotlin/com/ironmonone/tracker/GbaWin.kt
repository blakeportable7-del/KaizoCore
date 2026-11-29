package com.ironmonone.tracker

/**
 * When a GBA run is won: the final trainer beaten in a battle the tracker saw (2026-11-29, Blake: players were told
 * they won "before they actually get to the point where they win").
 *
 * GbaTracker.readGameOver used to read gBattleOutcome and gTrainerBattleOpponent_A on every poll, in or out of battle,
 * and call the run won when they read 1 and a final trainer. Both are stale between battles. The game sets the
 * opponent as soon as a trainer's script starts, before its talk and before the battle, and gBattleOutcome keeps 1
 * from the last battle won until the next battle clears it. So walking up to the Champion after beating the last of
 * the Elite Four read "won, against the Champion" for the whole of his speech, and the run was latched as WON before
 * the Champion battle began. The reference only asks once a battle's data is ready (Battle.lua:190), which is after
 * the battle has cleared the outcome.
 *
 * Now, as GbWin does for the Game Boy: the final trainer's battle has to be seen running (in battle, opponent final,
 * outcome still 0), and only then does an outcome of 1 against that trainer count. The win holds until the next battle
 * begins, so the app's latch takes it once.
 */
internal class GbaWin(private val finalTrainers: Set<Int>) {
    private var vsFinal = false
    private var won = false

    /**
     * One read. [inBattle]: the tracker's battle has started and its data is ready. [outcome]: gBattleOutcome, -1 when
     * unread. [opponent]: gTrainerBattleOpponent_A, -1 when unread. True while won.
     */
    fun read(inBattle: Boolean, outcome: Int, opponent: Int): Boolean {
        val final = opponent >= 0 && opponent in finalTrainers
        if (inBattle && outcome == 0) {
            // A battle is running: a new one ends any win held from before, and this one counts only against a final trainer.
            won = false
            vsFinal = final
            return false
        }
        if (vsFinal && outcome == 1 && final) won = true
        // Lost, drew, ran or blacked out: the final battle is over without a win.
        else if (vsFinal && outcome > 1) vsFinal = false
        return won
    }
}
