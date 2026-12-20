package io.globex.commerce.events;

public interface EventTransport { void send(Event event) throws Exception; }
