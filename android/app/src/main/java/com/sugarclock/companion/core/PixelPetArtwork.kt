package com.sugarclock.companion.core

/**
 * Centered awake samples of the production companion renderer in `companion.h`.
 * Driven by `CompanionSpec.pets` / `CompanionSpec.petPalette` and verified against
 * `protocol/fixtures/companions.json` (77 frames across all 7 pets).
 */
enum class PixelPetArtwork(val id: Int) {
    FISH(0),
    GHOST(1),
    AXOLOTL(2),
    DINOSAUR(3),
    TURTLE(4),
    OCTOPUS(5),
    RED_PANDA(6);

    private val spec: CompanionSpec.PetSpec get() = CompanionSpec.pets[id]
    val displayName: String get() = spec.name
    val species: String get() = spec.species
    val description: String get() = spec.description
    private val sprite: List<String> get() = spec.sprite

    /**
     * A null frame gives the calm static pose for Reduce Motion. Animated frames
     * advance at the clock's 100 ms frame cadence (10 FPS), including short happy bursts.
     */
    fun pixels(frame: Int?): IntArray {
        val grid = glyphs(frame)
        val out = IntArray(32 * 8)
        for (y in 0 until 8) {
            val row = grid[y]
            for (x in 0 until 32) {
                out[y * 32 + x] = palette[row[x]] ?: 0
            }
        }
        return out
    }

    val rows: List<String>
        get() = glyphs(null).map { String(it) }

    internal fun glyphs(frame: Int?): Array<CharArray> {
        val tick = maxOf(0, frame ?: 0) % 1_000_000
        val ms = tick * 100
        val happy = frame != null && tick % 80 < 16
        val phase = (ms / if (happy) 220 else 650) % 2
        val pet = Array(8) { CharArray(14) { '.' } }

        fun put(x: Int, y: Int, color: Char) {
            if (x in 0 until 14 && y in 0 until 8) pet[y][x] = color
        }

        fun draw(x: Int, y: Int) {
            sprite.forEachIndexed { sy, row ->
                row.forEachIndexed { sx, c ->
                    if (c != '.') put(x + sx, y + sy, c)
                }
            }
        }

        when (this) {
            FISH -> {
                val sy = (ms / 1600) % 2
                draw(0, sy)
                if (phase == 1) {
                    put(12, sy + 3, '.')
                    put(11, sy, 'Y')
                    put(11, sy + 6, 'Y')
                }
            }
            GHOST -> {
                val sy = (ms / 1400) % 2
                draw(3, sy)
                for (x in 1 until 8) {
                    put(3 + x, sy + 6, if ((x + phase) % 3 == 0) '.' else 'M')
                }
                if (happy) {
                    put(3, sy + 3, 'W')
                    put(11, sy + 3, 'W')
                    put(2, sy + if (phase == 1) 2 else 3, 'W')
                    put(12, sy + if (phase == 1) 2 else 3, 'W')
                }
            }
            AXOLOTL -> {
                draw(2, 0)
                if (happy) {
                    put(2, 0, 'G')
                    put(12, 0, 'G')
                    put(1, if (phase == 1) 1 else 3, 'G')
                    put(13, if (phase == 1) 1 else 3, 'G')
                    if (phase == 1) {
                        put(3, 0, '.')
                        put(11, 0, '.')
                    }
                } else if (phase == 1) {
                    put(3, 0, '.')
                    put(11, 0, '.')
                    put(2, 1, 'G')
                    put(12, 1, 'G')
                }
            }
            DINOSAUR -> {
                draw(1, 0)
                if (phase == 1) {
                    put(4, 7, '.')
                    put(8, 7, '.')
                    put(6, 7, 'D')
                    put(9, 7, 'D')
                }
            }
            TURTLE -> {
                draw(0, 0)
                if (phase == 1) {
                    put(2, 7, '.')
                    put(7, 7, '.')
                    put(4, 7, 'L')
                    put(9, 7, 'L')
                }
                if (happy) {
                    put(10, 6, 'L')
                    put(11, if (phase == 1) 5 else 6, 'L')
                }
            }
            OCTOPUS -> {
                draw(0, 0)
                if (phase == 1) {
                    put(1, 7, '.')
                    put(10, 7, '.')
                    put(3, 7, 'V')
                    put(8, 7, 'V')
                }
                if (happy) {
                    put(0, 4, 'V')
                    put(11, 4, 'V')
                    put(1, if (phase == 1) 3 else 5, 'V')
                    put(10, if (phase == 1) 3 else 5, 'V')
                }
            }
            RED_PANDA -> {
                draw(0, 0)
                if (phase == 1) {
                    put(7, 7, '.')
                    put(8, 7, '.')
                    put(9, 7, 'O')
                    put(10, 6, 'Y')
                }
                if (happy) {
                    put(0, if (phase == 1) 4 else 5, 'O')
                    put(6, if (phase == 1) 4 else 5, 'O')
                }
            }
        }

        var left = Int.MAX_VALUE
        var right = -1
        for (y in 0 until 8) {
            for (x in 0 until 14) {
                if (pet[y][x] != '.') {
                    if (x < left) left = x
                    if (x > right) right = x
                }
            }
        }
        val result = Array(8) { CharArray(32) { '.' } }
        if (right < left) return result
        val offset = (32 - (right - left + 1)) / 2 - left
        for (y in 0 until 8) {
            for (x in 0 until 14) {
                if (pet[y][x] != '.') {
                    val destX = x + offset
                    if (destX in 0 until 32) result[y][destX] = pet[y][x]
                }
            }
        }
        return result
    }

    companion object {
        val palette: Map<Char, Int> = CompanionSpec.petPalette

        fun fromId(id: Int): PixelPetArtwork? = entries.firstOrNull { it.id == id }
    }
}
