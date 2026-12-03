# Sprint 5: Impairment and Reconnection, and Archtecture and Restrospective

**Student Name:** Eli Povolny \
**Date:** 2026/9/16 \
**Course:** CS 457 - Computer Networks  

## Impairment & Stateful Reconnection

### CML Link Condition Verifications

### Wireshark Link Degradation Analysis

### Stateful Reconnection Console Logs


## Architectural Choices & Project Retrospective

### Architectural Model Selection (Threads vs. Selectors):
For my concurrent networking I chose to use `selectors`. My rationale behind this choice was that they are very simple to use safely, and that they can handle low rate connections with minimal overhead which fits well with the specifications of my game. 

Regarding simplicity, they are inherently thread safe, and allow for very direct implementation of my server state machine. This allowed for easy verification that my code, which was AI generated, worked correctly, and followed my network and state machine specifications. 

As far as performace is concerned, selectors are a very lightweight solution due to the elimination of thread safety measures like synchronization and context switching. This comes at the expense of scalability, but in the context of the very low traffic volume required for my game, that is acceptable.  

### Library Choices & Rationale:

#### Networking and Concurrency:

- `socket`: Creates TCP/IPv4 (`AF_INET`, `SOCK_STREAM`) sockets for the server and client, handles non-blocking connections, and performs DNS hostname resolution (`socket.gethostbyname`/ `socket.gaierror`)

- `selectors` / `select`: Used for non-blocking IO across multiple sockets as justified above. 

#### Protocol, State, & Time

- `json`: Serializes protocol messages to newline-delimited JSON (`json.dumps`) and parses incoming messages (`json.loads`)

- `jsonschema`: This is the only **external** library which I used. It is used to directly validate incoming and outgoing messages against the schemas defined in [src/protocol.py](src/protocol.py)

- `enum`: Used to define the states for the server finite state machine

- `time`: Generates message timestamps using `time.time()` and tracks reconnection deadline. Additionally used for pacing asynchronous tests. 

#### CLI and Diagnostics

- `argparse`: Parses command-line flags (`-p`/`--port` on the server, `-i`/`--host` and `-p`/`--port` on the client)

- `sys`: Writes fatal error messages to `sys.stderr` and exits with status codes via `sys.exit()` in the client, server, and tests. 

- `logging`: Provides a module-level logger (`logging.getLogger`) for server lifecycle, connection, and error events.

#### Testing only

- `unittest`: Structures and runs unit and integration tests. 

- `io`: Captures CLI interactions during unit tests. 

- `threading`: Runs the GameServer event loop in background daemon threads during end-to-end socket integration tests. (Note that the server still uses `selectors` for concurrency, this just allows for running the server and interacting with it from the same program).

### Project Retrospective:

- What Went Right: The planning stage, so the first three sprints, went well for me. The architecture decisions I made and the specifications that I wrote worked well, so when I went to let the AI wrote the actual code in sprint 4, everything worked with no input. 


- What Could Be Improved: The biggest thing I could have improved would be putting more effort into planning the exact implementation of the reconnection behavior required for sprint 5. Instead of understanding exactly why the client didn't reconnect to an existing game after the terminal was closed, I let the AI take too much of the lead in diagnosing and fixing the issue. This decreased my understanding of the code and forced me to have to understand what the AI implemented as opposed to making it do what I understood, which could cause problems on longer projects. Just because I didn;t need to keep this project maintainable at this point, doesn't mean I shouldn't have anyway. 

