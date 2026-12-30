package com.ironmonone.pc

import java.io.File

/**
 * Where the desktop tests find the games and the team's patch: IRONMON_ROMS / IRONMON_HNS (or the sibling hns folder
 * beside IRONMON_ROMS), else this checkout's or the main checkout's .vendor folder (never in the repo, never copied
 * into it). Without them a test returns early; under IRONMON_REQUIRE_DUMPS=1 (the release gate) a missing file fails.
 */
object TestFiles {
    val repo: File = File(System.getProperty("kaizocore.repo") ?: "..").absoluteFile

    private val vendors: List<File> by lazy {
        val out = ArrayList<File>()
        var d: File? = repo
        while (d != null) {
            out += File(d, ".vendor")
            val git = File(d, ".git")
            if (git.isFile) {
                val text = git.readText().replace('\\', '/')
                if ("gitdir:" in text) {
                    val raw = text.substringAfter("gitdir:").trim()
                    if ("/.git/" in raw) out += d.resolve(raw.substringBefore("/.git/")).resolve(".vendor")
                }
            }
            d = d.parentFile
        }
        out
    }

    private fun romDirs(): List<File> {
        val out = ArrayList<File>()
        System.getenv("IRONMON_ROMS")?.takeIf { it.isNotBlank() }?.let(::File)?.takeIf { it.isDirectory }?.let { out += it }
        vendors.forEach { out += File(it, "roms") }
        return out.distinctBy { it.canonicalFile }
    }

    private fun hnsDirs(): List<File> {
        val out = ArrayList<File>()
        System.getenv("IRONMON_HNS")?.takeIf { it.isNotBlank() }?.let(::File)?.takeIf { it.isDirectory }?.let { out += it }
        System.getenv("IRONMON_ROMS")?.takeIf { it.isNotBlank() }?.let { File(it).absoluteFile.parentFile }?.let { File(it, "hns") }?.takeIf { it.isDirectory }?.let { out += it }
        vendors.forEach { out += File(it, "hns") }
        return out.distinctBy { it.canonicalFile }
    }

    private fun findIn(dirs: List<File>, name: String, label: String): File? {
        val f = dirs.map { File(it, name) }.firstOrNull { it.isFile }
        if (f == null && System.getenv("IRONMON_REQUIRE_DUMPS") == "1") throw AssertionError("IRONMON_REQUIRE_DUMPS: $label is missing")
        return f
    }

    /** KaizoCore PC's comfort build (the client's easter eggs, patch 0061), by its CRC: hns-kaizo-F4E28E3D.gba, else a
     *  hns-kaizo.gba of that CRC. The app's build and older ones lie in the same folders. */
    val comfortBuild: File? by lazy {
        val want = com.ironmonone.core.RomKind.HNS_PC_BUILD_CRC
        System.getenv("IRONMON_HNS_PC_ROM")?.takeIf { it.isNotBlank() }?.let { File(it) }?.takeIf { it.isFile }?.let { return@lazy it }
        val f = hnsDirs().flatMap { listOf(File(it, "hns-kaizo-%08X.gba".format(want)), File(it, "hns-kaizo.gba")) }
            .firstOrNull { it.isFile && java.util.zip.CRC32().apply { update(it.readBytes()) }.value == want }
        if (f == null && System.getenv("IRONMON_REQUIRE_DUMPS") == "1") throw AssertionError("IRONMON_REQUIRE_DUMPS: hns-kaizo-%08X.gba is missing".format(want))
        f
    }
    /** The Android app's comfort build (no easter eggs, patch 0061), by its CRC: hns-kaizo-F5F37A8E.gba or hns-kaizo.gba. */
    val appBuild: File? by lazy {
        val want = com.ironmonone.core.RomKind.HEARTSOUL_KAIZO_206.expectedCrc
        hnsDirs().flatMap { listOf(File(it, "hns-kaizo-%08X.gba".format(want)), File(it, "hns-kaizo.gba")) }
            .firstOrNull { it.isFile && java.util.zip.CRC32().apply { update(it.readBytes()) }.value == want }
            ?: run { if (System.getenv("IRONMON_REQUIRE_DUMPS") == "1") throw AssertionError("IRONMON_REQUIRE_DUMPS: hns-kaizo-%08X.gba is missing".format(want)); null }
    }
    /** The official Heart & Soul 2.0.6, CRC 01713508. */
    val official206: File? by lazy { findIn(romDirs(), "hns-206.gba", "roms/hns-206.gba") }
    /** Pokemon Emerald (USA), CRC 1F1C08FB. */
    val emerald: File? by lazy { findIn(romDirs(), "emerald-u.gba", "roms/emerald-u.gba") }
    /** The Heart & Soul team's 2.0.6 patch (theirs, never shipped). */
    val teamPatch: File? by lazy { findIn(hnsDirs(), "pokemonHnS_v2.0.6.ups", "hns/pokemonHnS_v2.0.6.ups") }

    fun tempDir(name: String): File = File(System.getProperty("java.io.tmpdir"), "kcpc-test-$name-${System.nanoTime()}").apply { mkdirs() }
}
