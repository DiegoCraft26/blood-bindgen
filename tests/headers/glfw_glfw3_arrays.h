// has: pub struct State {
// has: pub fn State.zero() -> State { State { buttons: [0; 15], axes: [0.0; 6] } }
#include <stdint.h>
#include <stdbool.h>
typedef struct State {
    unsigned char buttons[15];
    float axes[6];
} State;
