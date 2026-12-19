#pragma once
#include <stdint.h>

namespace compact_digits {
// Row bitmasks, with the most significant of width bits at the left.
const uint8_t tall_digits[10][7] = {
    {6,9,9,9,9,9,6}, {2,6,2,2,2,2,7}, {6,9,1,2,4,8,15},
    {14,1,1,6,1,1,14}, {9,9,9,15,1,1,1}, {15,8,8,14,1,1,14},
    {6,8,8,14,9,9,6}, {15,1,2,2,4,4,4}, {6,9,9,6,9,9,6},
    {6,9,9,7,1,1,6}
};
const uint8_t small_digits[10][5] = {
    {7,5,5,5,7}, {2,6,2,2,7}, {6,1,2,4,7}, {6,1,2,1,6},
    {5,5,7,1,1}, {7,4,6,1,6}, {3,4,7,5,7}, {7,1,2,2,2},
    {7,5,7,5,7}, {7,5,7,1,6}
};
} // namespace compact_digits
