#include <stdbool.h>

enum FailurePoint { noFailure, createPort, getSource, registerArrival, registerRemoval };

void beginListeningTest(enum FailurePoint failure);
void deliverAttachment(bool attached);
int finishListeningTest(void);
