package com.ironmonone.app

import com.ironmonone.core.RomKind
import java.io.File

/**
 * "Nuzlocke fair" (2026-09-30, UX audit P0-7): what a randomized Nuzlocke starts from unless the player picks an
 * IronMON mode instead.
 *
 * The Randomizer preset used to start the official Kaizo IronMON settings, with every level raised (about 60
 * percent on Emerald, with the official level pass), and the screen called it "Standard on a randomized game". A
 * Nuzlocke player asking for a randomized game wants the game mixed up, not an IronMON challenge. This is the
 * common Nuzlocke choice: wild Pokémon and trainers' teams random, each close in strength to the one it replaces,
 * levels as the game has them, and nothing else touched, so the starters, evolutions and items are the game's own
 * and the dupes clause keeps working.
 *
 * It is made through GameBuild, the same code as Build your own, and kept in the settings folder under a name in
 * parentheses ("RSE (Nuzlocke fair).rnqs"), which RulesetCatalog ranks behind every official file: it is never an
 * IronMON mode, and nothing shows it as one.
 *
 * Random starters (2026-12-07, asked for by a player whose rival's starter was random and their own was not): an
 * option, off unless the player turns it on, since the game's own starters are the common Nuzlocke choice. It is
 * Build your own's Random starters (GameBuild.Starters.Random, startersMod COMPLETELY_RANDOM), not a second way of
 * doing it, as Blake asked (2026-12-06). It is kept in a file of its own ("RSE (Nuzlocke fair, random starters).rnqs"),
 * so the plain file is never changed under a player.
 */
internal object NuzlockeFair {
    const val KEY = "fair"
    const val LABEL = "Nuzlocke fair"
    const val LINE = "Wild Pokémon and trainers' teams are random, each close in strength to the one it replaces. " +
        "Levels stay as the game has them, and nothing else is changed."
    /** What an IronMON mode says when it is picked here instead. */
    const val IRONMON_LINE = "An IronMON mode's settings, which are harder than most Nuzlockes. Read the mode's rules for what they change."

    /** The answers GameBuild gives the plan: its choice ids and answer ids. */
    val PICKS: Map<String, String> = mapOf("wild" to "similar", "trainers" to "similar")

    /** The random starters switch, shown under [LINE] while Nuzlocke fair is picked. */
    const val STARTERS_TITLE = "Random starters"
    const val STARTERS_DETAIL = "Your starters are random Pokémon, like the rival's. Off: the game's own starters."

    private const val NAME = "Nuzlocke fair"
    private const val NAME_RANDOM_STARTERS = "Nuzlocke fair, random starters"

    /** The file's name for [kind]: GameBuild's naming, so a Nat. Dex build gets its own. */
    fun fileName(kind: RomKind, randomStarters: Boolean = false): String =
        GameBuild.fileName(kind, null, if (randomStarters) NAME_RANDOM_STARTERS else NAME)!!

    /** What GameBuild is asked for: the two picks, and the starters random only when the player asked. */
    fun plan(randomStarters: Boolean): GameBuild.Plan =
        GameBuild.Plan(picks = PICKS, starters = if (randomStarters) GameBuild.Starters.Random else GameBuild.Starters.Keep)

    /**
     * The settings file for [kind], made the first time it is asked for and kept. A file the player renamed or
     * deleted is simply made again.
     */
    fun file(store: PrepStore, kind: RomKind, randomStarters: Boolean = false): Result<File> = runCatching {
        val name = fileName(kind, randomStarters)
        store.listSettings().firstOrNull { it.name == name }
            ?: GameBuild.save(store, kind, plan(randomStarters), facts = null,
                typedName = if (randomStarters) NAME_RANDOM_STARTERS else NAME).getOrThrow()
    }
}
